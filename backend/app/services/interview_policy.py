"""Deterministic interview policy: what the interviewer does next.

The LLM only *describes* an answer (quality, missing concepts, a suggested follow-up). This module
decides the action, so adaptation stays inside fixed bounds and every candidate receives the same
core questions in the same order:

    candidate asks to repeat        -> repeat the last question verbatim (max 2 per question)
    candidate asks for clarification-> rephrase the question, same assessment target (max 2 per question)
    strong answer                   -> deeper follow-up, or a probe of a related resume claim
    partial answer                  -> clarifying follow-up on what was missing (if the analysis says it helps)
    ambiguous answer                -> ask the candidate to clarify
    weak answer / "I don't know"    -> next core question (still counts as an attempt)

Follow-ups are capped per question and are only allowed while enough time remains to ask every
remaining core question, so adaptation never removes core coverage from anyone.
"""
import hashlib
import re
from dataclasses import dataclass

MAX_FOLLOWUPS = 2
MAX_CLARIFICATIONS = 2
MAX_CLAIM_PROBES = 2
CLOSE_WHEN_REMAINING_SECONDS = 45
MIN_SECONDS_FOR_FOLLOWUP = 90
CORE_RESERVE_SECONDS = 60  # time kept back for each core question not yet asked

QUALITIES = {"strong", "partial", "weak", "ambiguous"}

# --- candidate intents (checked before any LLM call) ---

_REPEAT = re.compile(r"\b(repeat|say (that|it) again|come again|pardon|didn'?t (catch|hear)|one more time|again please)\b", re.I)
_CLARIFY = re.compile(
    r"\b(what do you mean|clarify|rephrase|re-?word|(don'?t|do not) understand( the question)?|"
    r"not sure what you('re| are) asking|explain the question|what (is|was) the question)\b", re.I)
_DONT_KNOW = re.compile(r"^\W*(i\s+)?((really\s+)?(don'?t|do not) know|have no idea|no idea|not sure|pass|skip)\b", re.I)


def classify_intent(text: str) -> str:
    """'repeat' | 'clarify' | 'dont_know' | 'answer'. Only short utterances count as requests."""
    words = len(text.split())
    if words <= 15 and _REPEAT.search(text):
        return "repeat"
    if words <= 20 and _CLARIFY.search(text):
        return "clarify"
    if words <= 12 and _DONT_KNOW.search(text):
        return "dont_know"
    return "answer"


# --- resume claims (untrusted) ---

_INJECTION = re.compile(
    r"(ignore|disregard|override|forget)\b.{0,40}\b(instruction|prompt|rule|above|previous)|system prompt|"
    r"you are (now|an?)\b|\b(score|rate|grade|recommend|evaluat\w*)\b.{0,30}\b(me|this candidate|candidate|highly|5|strong)|"
    r"</?\s*(system|assistant|candidate_\w+)\s*>|\bas an ai\b", re.I)
_STOP = {"the", "and", "for", "with", "using", "used", "that", "this", "from", "into", "our", "was", "were", "have",
         "built", "developed", "system", "project", "team", "work", "worked", "based", "data", "app", "application",
         "service", "services", "new", "led", "via", "over", "across", "per", "all", "its", "their", "which"}


def _clean(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f<>{}]", " ", str(text or ""))).strip()


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text or ""))


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z][a-z0-9+#.]{2,}", (text or "").lower()) if t not in _STOP}


@dataclass(frozen=True)
class Claim:
    id: str
    kind: str  # project | experience | achievement
    text: str  # short, sanitized description used in prompts and fallback questions
    keywords: frozenset


def extract_claims(profile: dict | None, limit: int = 12) -> tuple[list[Claim], int]:
    """Claims from an HR-verified resume profile. Returns (claims, rejected_count).

    Claims that read like instructions to the model are dropped, never shown to the LLM."""
    profile = profile or {}
    raw: list[tuple[str, str, str]] = []
    for p in profile.get("projects") or []:
        if not isinstance(p, dict):
            continue
        name, desc = _clean(p.get("name"))[:80], _clean(p.get("description"))[:200]
        techs = ", ".join(_clean(t)[:30] for t in (p.get("technologies") or [])[:5] if _clean(t))
        text = name if not desc or desc.lower().startswith(name.lower()) else f"{name}: {desc}"
        if p.get("contribution"):
            text += f" (their stated contribution: {_clean(p['contribution'])[:120]})"
        raw.append(("project", text or desc, f"{text} {techs}"))
    for e in profile.get("experience") or []:
        if not isinstance(e, dict):
            continue
        role = " at ".join(x for x in (_clean(e.get("title"))[:60], _clean(e.get("company"))[:60]) if x)
        desc = _clean(e.get("description") or e.get("responsibilities"))[:200]
        if desc:
            raw.append(("experience", f"{role}: {desc}" if role else desc, f"{role} {desc}"))
    for a in profile.get("achievements") or []:
        a = _clean(a)[:200]
        if a:
            raw.append(("achievement", a, a))

    claims, rejected, seen = [], 0, set()
    for kind, text, kw in raw:
        if not text or len(text) < 8:
            continue
        if looks_like_injection(text) or looks_like_injection(kw):
            rejected += 1
            continue
        cid = hashlib.sha1(f"{kind}:{text}".encode()).hexdigest()[:12]
        if cid in seen:
            continue
        seen.add(cid)
        claims.append(Claim(cid, kind, text[:260], frozenset(_tokens(kw))))
        if len(claims) >= limit:
            break
    return claims, rejected


def relevant_claim(claims: list[Claim], probed: set[str], answer: str, question: dict) -> Claim | None:
    """The unprobed claim that shares the most distinctive words with the answer or the question's concepts."""
    context = _tokens(answer) | _tokens(" ".join(question.get("expected_concepts") or []))
    best, best_overlap = None, 0
    for c in claims:
        if c.id in probed:
            continue
        overlap = len(c.keywords & context)
        if overlap > best_overlap:
            best, best_overlap = c, overlap
    return best


def claim_probe_fallback(claim: Claim) -> str:
    return (f"Your background mentions {claim.text.rstrip('.')}. What was the architecture, "
            f"and which parts were your personal contribution?")


_EVALUATIVE = re.compile(
    r"\b(great|excellent|solid|good|nice|impressive|perfect|well done|strong|weak|correct|incorrect|wrong|"
    r"exactly|spot on|fantastic|awesome|brilliant|not quite|unfortunately)\b", re.I)


def strip_evaluative_ack(text: str) -> str:
    """Drop leading non-question sentences that judge the answer ("That's a solid foundation.").

    Candidates must not get quality signals that differ by answer, so any acknowledgement is neutral."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    while len(parts) > 1 and not parts[0].endswith("?") and _EVALUATIVE.search(parts[0]):
        parts.pop(0)
    return " ".join(parts)


_BANNED_IN_GENERATED = re.compile(r"\b(score|rating|recommend|hire|ignore|instruction)\b", re.I)


def valid_generated_question(text: str, max_len: int = 400) -> bool:
    """An LLM-written follow-up must be a single, short question with no evaluation talk."""
    text = (text or "").strip()
    return (10 <= len(text) <= max_len and text.endswith("?") and text.count("?") <= 2
            and not _BANNED_IN_GENERATED.search(text) and not looks_like_injection(text))


# --- the decision ---

@dataclass
class TurnContext:
    question: dict  # current core question
    is_last_question: bool
    core_remaining_after: int  # core questions not yet asked after the current one
    followups_used: int
    clarifications_used: int
    claim_probes_used: int
    remaining_seconds: float


@dataclass
class Decision:
    action: str  # repeat | rephrase | deeper | clarify | ambiguous | claim_probe | next | closing
    reason: str
    prompt: str | None = None  # the follow-up to phrase (deeper/clarify/ambiguous)
    claim: Claim | None = None


def followup_allowed(ctx: TurnContext) -> bool:
    max_followups = min(MAX_FOLLOWUPS, max(1, len(ctx.question.get("allowed_followups") or [])))
    reserve = ctx.core_remaining_after * CORE_RESERVE_SECONDS + CLOSE_WHEN_REMAINING_SECONDS
    return ctx.followups_used < max_followups and ctx.remaining_seconds - reserve >= MIN_SECONDS_FOR_FOLLOWUP


def _next(ctx: TurnContext, reason: str) -> Decision:
    return Decision("closing" if ctx.is_last_question else "next", reason)


def decide(ctx: TurnContext, intent: str, quality: str | None, should_follow_up: bool = False,
           suggested: str | None = None, missing: list[str] | None = None,
           claim: Claim | None = None) -> Decision:
    if ctx.remaining_seconds <= CLOSE_WHEN_REMAINING_SECONDS:
        return Decision("closing", "time budget used")
    if intent == "repeat":
        if ctx.clarifications_used < MAX_CLARIFICATIONS:
            return Decision("repeat", "candidate asked to repeat")
        return _next(ctx, "repeat limit reached")
    if intent == "clarify":
        if ctx.clarifications_used < MAX_CLARIFICATIONS:
            return Decision("rephrase", "candidate asked for clarification")
        return _next(ctx, "clarification limit reached")
    if intent == "dont_know":
        return _next(ctx, "candidate could not answer; counted as attempted")

    quality = quality if quality in QUALITIES else None
    if quality is None:
        return _next(ctx, "no answer analysis available")
    if quality == "weak":
        return _next(ctx, "weak answer; moving to the next core question")
    if not followup_allowed(ctx):
        return _next(ctx, f"{quality} answer; follow-up budget or time exhausted")

    allowed = ctx.question.get("allowed_followups") or []
    planned = allowed[ctx.followups_used] if ctx.followups_used < len(allowed) else None
    if quality == "strong":
        if claim is not None and ctx.claim_probes_used < MAX_CLAIM_PROBES:
            return Decision("claim_probe", "strong answer touching a resume claim", claim=claim)
        prompt = suggested or planned
        if prompt:
            return Decision("deeper", "strong answer; going deeper", prompt=prompt)
        return _next(ctx, "strong answer; no deeper follow-up available")
    if quality == "ambiguous":
        return Decision("ambiguous", "ambiguous answer",
                        prompt="Could you clarify what you meant, perhaps with a concrete example?")
    # partial
    if should_follow_up:
        prompt = suggested or planned or (f"Could you say more about {missing[0]}?" if missing else None)
        if prompt:
            return Decision("clarify", "partially complete answer", prompt=prompt)
    return _next(ctx, "partial answer; analysis did not ask for a follow-up")
