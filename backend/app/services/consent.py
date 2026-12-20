"""Informed consent, spoken and shown, before anything is recorded or the interview starts.

The AI interviewer reads the disclosure aloud (and it is shown as text). The candidate answers by voice, by typing,
or with the buttons. Only a clear "yes" is consent; silence, uncertainty or "yes, but ..." is never consent.
A "no" ends the attempt without pressure (consent_declined). Questions about recording and privacy are answered
from the same disclosure, then the question is asked again.

Each decision is stored as an append-only ConsentRecord with the policy version, a hash of the exact disclosure,
the disclosure itself (retention, providers, recorded streams) and the candidate's words.
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from app.config import get_settings
from app.services.media_storage import recording_active
from app.services import intent as intents
from app.services.proctoring import required_signals, records_camera
from app.services.recordings import retention_days

CONSENT_QUESTION = ("Do you agree to these arrangements and want to start the interview? "
                    "Please say yes to continue, or no if you do not want to take part.")
UNCLEAR = ("Sorry, I need a clear answer before we can begin. " + CONSENT_QUESTION)


def providers() -> list[dict]:
    """External processors that receive candidate data in this deployment."""
    s = get_settings()
    out = []
    if s.llm_provider == "mock":
        out.append({"name": "None (development mock)", "purpose": "AI interviewer and evaluator run locally",
                    "data": "Nothing leaves the server"})
    else:
        if s.groq_api_key:
            out.append({"name": "Groq", "purpose": "AI interviewer and evaluation (language model)",
                        "data": "Interview transcript text and the role's job description"})
        if s.openrouter_api_key:
            out.append({"name": "OpenRouter", "purpose": "Backup language model when Groq is unavailable",
                        "data": "Interview transcript text"})
    if s.gnani_api_key:
        out.append({"name": "Gnani (Vachana)", "purpose": "Speech-to-text and the interviewer's voice",
                    "data": "Your spoken answers (audio) and the interviewer's questions (text)"})
    return out


def disclosure(interview, candidate, org) -> dict:
    s = get_settings()
    mode = interview.proctoring_mode
    accommodated = bool(candidate.proctoring_accommodation)
    required = required_signals(mode, accommodated)
    recording = recording_active()
    days = retention_days(org)
    streams = []
    if recording:
        streams.append("microphone audio and the interviewer's voice")
        if records_camera(accommodated):
            streams.append("camera video")
        if "screen" in required:
            streams.append("your shared screen")
    on_exit = ("is deleted immediately" if s.recording_on_withdrawal == "delete"
               else f"is kept for {days} days for the hiring team, unless you also withdraw consent to recording")
    provider_names = [p["name"] for p in providers() if not p["name"].startswith("None")]
    d = {
        "policy_version": s.consent_policy_version,
        "ai_interviewer": True,
        "recording_enabled": recording,
        "recorded_streams": streams,
        "camera_used": records_camera(accommodated) or "camera" in required,
        "screen_shared": "screen" in required,
        "microphone_transcribed": True,
        "access": "Only authorised members of the hiring team at the employer can view recordings and transcripts.",
        "purpose": ("To let the hiring team review your interview fairly, check the AI's evaluation against what you "
                    "actually said, and look into any technical issues during the interview."),
        "media_retention_days": days,
        "transcript_retention_days": s.retention_transcript_days,
        "providers": providers(),
        "on_withdrawal": s.recording_on_withdrawal,
        "on_consent_withdrawal": "delete",
        "monitoring": bool(required) or mode != "off",
        "accommodated": accommodated,
    }
    parts = [
        f"Hello {candidate.name}. Before we begin, I need to explain how this interview works and ask for your consent.",
        "I am an AI interviewer. I will ask the questions, and people on the hiring team will review the interview "
        "and make every decision.",
    ]
    if recording:
        parts.append(f"With your consent, the interview is recorded: {', '.join(streams)}. "
                     "Your microphone audio is also transcribed into text.")
    else:
        parts.append("Your microphone audio is transcribed into text. Nothing else is recorded.")
    if d["screen_shared"]:
        parts.append("You will be asked to share your screen, and it will be recorded.")
    parts.append(f"{d['access']} {d['purpose']}")
    if recording:
        parts.append(f"Recordings are deleted automatically after {days} days. Transcripts and the evaluation are kept "
                     f"for up to {s.retention_transcript_days} days.")
    if provider_names:
        parts.append(f"These service providers process your data for us: {', '.join(provider_names)}.")
    if d["monitoring"]:
        parts.append("The page notes technical events, such as leaving fullscreen or the camera stopping. "
                     "These are not proof of anything, are reviewed by a person, and never change your score.")
    parts.append("You can decline now, or stop at any time by saying that you want to end the interview. "
                 f"If you stop early, the recording made so far {on_exit}. If you withdraw consent to recording, "
                 "the recording is deleted and your answers are not evaluated.")
    parts.append(CONSENT_QUESTION)
    d["spoken_text"] = " ".join(parts)
    d["sha256"] = hashlib.sha256(json.dumps({k: v for k, v in d.items() if k != "sha256"}, sort_keys=True,
                                            default=str).encode()).hexdigest()
    return d


def faq_answer(topic: str | None, d: dict) -> str:
    if topic == "recording":
        if not d["recording_enabled"]:
            return "Nothing is recorded except the text transcript of your answers."
        return (f"The recording includes {', '.join(d['recorded_streams'])}. {d['access']} "
                f"It is deleted automatically after {d['media_retention_days']} days.")
    if topic == "ai":
        return "Yes, I'm an AI interviewer. A person on the hiring team reviews the interview and makes every decision."
    if topic == "duration":
        return "The interview time is shown on screen. You can stop at any time."
    if topic == "scoring":
        return ("The AI prepares an evaluation from what you say, with quotes as evidence, and a person reviews it. "
                "Technical monitoring events never change the score.")
    if topic == "next_steps":
        return "After the interview the hiring team reviews it and contacts you about next steps."
    names = [p["name"] for p in d["providers"] if not p["name"].startswith("None")]
    return ("Your answers are used only for this hiring process. "
            + (f"Service providers that process them: {', '.join(names)}. " if names else "")
            + f"Recordings are deleted after {d['media_retention_days']} days.")


_CONSENT_NO = re.compile(r"^(?:no|nope|nah|not really|no thanks|no thank you|i decline|decline|i'?d rather not|"
                         r"i (?:do not|don'?t)(?: want to)?)[\s.!,]*(?:(?:thanks|thank you|sorry|i'?m sorry)[\s.!,]*)?$")
_PRIVACY_QUESTION = re.compile(r"\b(record|recording|video|camera|screen|privacy|data|store|stored|keep|delete|who|"
                               r"share|shared|provider|third part|gnani|groq|why)\b")


def interpret(text: str) -> dict:
    """{'decision': 'granted'|'declined'|'repeat'|'question'|'unclear', 'topic': str|None}."""
    t = intents.normalize(text)
    if not t:
        return {"decision": "unclear", "topic": None}
    it = intents.classify(text)
    if it.name in ("withdraw", "withdraw_consent"):
        return {"decision": "declined", "topic": None}
    if _CONSENT_NO.match(t) or re.match(r"^(i\s+)?(do not|don'?t)\s+(agree|consent|accept)\b", t) or \
            re.search(r"\b(i\s+)?(decline|refuse|do not consent|don'?t consent|do not agree|don'?t agree)\b", t):
        return {"decision": "declined", "topic": None}
    if intents.is_yes(text):
        return {"decision": "granted", "topic": None}
    if it.name == "repeat" or it.name == "clarify":
        return {"decision": "repeat", "topic": None}
    if it.name == "candidate_question":
        return {"decision": "question", "topic": it.topic}
    if t.endswith("?") or _PRIVACY_QUESTION.search(t):
        topic = "recording" if re.search(r"\b(record|video|camera|screen|delete|keep|store)\w*", t) else "data"
        return {"decision": "question", "topic": topic}
    return {"decision": "unclear", "topic": None}


def now() -> datetime:
    return datetime.now(timezone.utc)
