"""Recruitment pipeline stages and the only allowed transitions between them.

File-level states (uploaded, parsing, failed) live on ResumeUpload; a Candidate row exists from
'needs_review' onward. Every change goes through set_stage(), which validates and audits it.
"""
import logging
from fastapi import HTTPException

logger = logging.getLogger(__name__)

STAGES = ["needs_review", "reviewed", "invited", "scheduled", "in_progress", "completed", "evaluated",
          "advanced", "hold", "rejected", "human_review", "withdrawn", "expired"]
# advanced = shortlisted. human_review = a recruiter asked a colleague (a human) to assess before deciding.
DECISION_STAGES = {"advanced", "hold", "rejected", "human_review"}

TRANSITIONS: dict[str, set[str]] = {
    "needs_review": {"reviewed"},
    "reviewed": {"needs_review", "invited", "scheduled"},
    "invited": {"invited", "scheduled", "in_progress", "withdrawn", "expired"},
    "scheduled": {"invited", "scheduled", "in_progress", "withdrawn", "expired"},
    # The personal link ran out before the candidate started. A recruiter may re-invite or decide.
    "expired": {"invited", "scheduled"} | DECISION_STAGES,
    "in_progress": {"completed", "withdrawn"},
    # The candidate ended the attempt (left, declined or withdrew consent). Recruiters may still decide.
    "withdrawn": DECISION_STAGES | {"evaluated"},
    "completed": {"evaluated"},
    "evaluated": {"evaluated"} | DECISION_STAGES,
    "advanced": DECISION_STAGES,
    "hold": DECISION_STAGES,
    "rejected": DECISION_STAGES,
    "human_review": DECISION_STAGES,
}

# Recruiter decisions -> stage. "reinterview" parks the candidate on hold: a fresh attempt is not automated yet.
DECISION_TO_STAGE = {"advance": "advanced", "hold": "hold", "reject": "rejected", "reinterview": "hold",
                     "shortlist": "advanced", "human_review": "human_review"}


class InvalidTransition(HTTPException):
    def __init__(self, current: str, target: str):
        super().__init__(409, f"Candidate cannot move from '{current}' to '{target}'")


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())


def set_stage(candidate, target: str, *, strict: bool = True) -> bool:
    """Move a candidate to `target`. Returns True if the stage changed.

    strict=True (recruiter actions): invalid moves raise 409.
    strict=False (system events such as a candidate starting): invalid moves are logged and ignored, so an
    unexpected pipeline state never interrupts a live interview.
    """
    if target not in STAGES:
        raise ValueError(f"Unknown stage {target}")
    current = candidate.stage or "needs_review"
    if current == target and target not in TRANSITIONS.get(current, set()):
        return False
    if not can_transition(current, target):
        if strict:
            raise InvalidTransition(current, target)
        logger.warning("Ignoring pipeline transition %s -> %s for candidate %s", current, target, candidate.id)
        return False
    candidate.stage = target
    return current != target
