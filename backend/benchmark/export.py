"""Export completed interviews as anonymised, unlabelled annotation drafts for human reviewers.

    python -m benchmark.export --interview <id> --consent-basis "<how candidates agreed to this use>" \\
        --out benchmark/drafts/<name>.jsonl

The output has transcript and blueprint only: reviews and reference are empty, to be filled by humans (see
docs/EVALUATION_BENCHMARK.md). AI scores are deliberately not exported, so reviewers are not anchored by them.
Names, emails, phone numbers and URLs are replaced with placeholders; reviewers should still check for other
identifying details before the file leaves the organisation.
"""
import argparse
import asyncio
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s().-]{7,}\d)(?!\d)")
_URL = re.compile(r"https?://\S+|www\.\S+", re.I)


def anonymise(text: str, names: list[str]) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _URL.sub("[URL]", text)
    text = _PHONE.sub("[PHONE]", text)
    for name in names:
        # Full name first, then its parts, longest first: deterministic output.
        for part in sorted(dict.fromkeys([name, *name.split()]), key=len, reverse=True):
            if len(part) >= 3:
                text = re.sub(rf"\b{re.escape(part)}\b", "[CANDIDATE]", text, flags=re.I)
    return text


async def drafts(interview_id: uuid.UUID, consent_basis: str) -> list[dict]:
    from sqlalchemy import select
    from app.database import async_session
    from app.models import Candidate, CandidateStatus, Conversation, Interview, Message, MessageRole
    from app.services.blueprint import effective_blueprint
    out = []
    async with async_session() as db:
        interview = (await db.execute(select(Interview).where(Interview.id == interview_id))).scalar_one()
        candidates = (await db.execute(select(Candidate).where(
            Candidate.interview_id == interview_id, Candidate.status == CandidateStatus.COMPLETED,
            Candidate.erased_at.is_(None)))).scalars().all()
        for c in candidates:
            conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == c.id))).scalar_one()
            messages = (await db.execute(select(Message).where(Message.conversation_id == conv.id)
                                         .order_by(Message.sequence_number))).scalars().all()
            if not any(m.role == MessageRole.CANDIDATE for m in messages):
                continue
            bp = await effective_blueprint(db, c, interview)
            out.append({
                "id": "iv-" + hashlib.sha256(f"{interview_id}:{c.id}".encode()).hexdigest()[:12],
                "source": "real_interview",
                "consent_basis": consent_basis,
                "transcript": [{"role": "candidate" if m.role == MessageRole.CANDIDATE else "interviewer",
                                "content": anonymise(m.content, [c.name or ""]), "competency": m.competency,
                                "kind": m.kind} for m in messages],
                "blueprint": {"version_label": f"{interview_id}/v{bp.get('version') or 'legacy'}",
                              "role": interview.role, "competency_weights": bp["competency_weights"],
                              "competency_descriptions": bp.get("competency_descriptions") or {},
                              "question_bank": bp.get("question_bank") or [],
                              "required_coverage": bp.get("required_coverage") or 0.6},
                "reviews": [],
                "reference": None,
                "slices": {},
            })
    return out


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--interview", required=True, type=uuid.UUID)
    ap.add_argument("--consent-basis", required=True,
                    help="How candidates agreed to their transcript being used for evaluator validation")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if len(args.consent_basis.strip()) < 10:
        print("Describe the consent basis (at least 10 characters).", file=sys.stderr)
        return 2
    rows = await drafts(args.interview, args.consent_basis.strip())
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"Wrote {len(rows)} unlabelled draft(s) to {args.out}. They are not benchmark items until humans review them.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
