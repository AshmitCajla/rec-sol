"""Interview (conversation) state machine.

Every change of Conversation.state goes through transition(), which rejects moves not listed in
ALLOWED and records each move in conversation.state_log (last 50), so a session can be reconstructed
after a refresh, network failure or instance restart.

Canonical lifecycle (public names from public_phase(), stored enum values in brackets):

    created [created/invited] -> consent_pending [waiting] -> consented [consent] -> proctoring_setup [setup]
      -> ready [ready] -> interviewing [active/speaking/listening/processing] <-> paused [paused/reconnecting]
      -> completed | candidate_withdrawn [withdrawn] | consent_declined [declined] | failed

Terminal states (completed, withdrawn, declined, failed) have no exits: a reconnect, a replayed message or a
stale browser tab can never restart an attempt that ended. A withdrawal is accepted from every non-terminal state.
"""
import logging
from datetime import datetime, timezone
from app.models import ConversationState as S

logger = logging.getLogger(__name__)

PRE_START = {S.CREATED, S.INVITED, S.WAITING, S.CONSENT, S.SETUP, S.READY}
LIVE = {S.ACTIVE, S.SPEAKING, S.LISTENING, S.PROCESSING, S.ASKING}
TERMINAL = {S.COMPLETED, S.FAILED, S.WITHDRAWN, S.DECLINED}
_END = {S.COMPLETED, S.FAILED, S.WITHDRAWN}
_PRE_CONSENT_END = {S.FAILED, S.WITHDRAWN, S.DECLINED}

ALLOWED: dict[S, set[S]] = {
    S.CREATED: {S.INVITED, S.WAITING, S.CONSENT} | _PRE_CONSENT_END,
    S.INVITED: {S.INVITED, S.WAITING, S.CONSENT} | _PRE_CONSENT_END,
    S.WAITING: {S.WAITING, S.CONSENT} | _PRE_CONSENT_END,
    S.CONSENT: {S.CONSENT, S.SETUP, S.READY, S.ACTIVE} | _END,
    S.SETUP: {S.SETUP, S.READY, S.ACTIVE} | _END,
    S.READY: {S.READY, S.SETUP, S.ACTIVE} | _END,
    S.ACTIVE: {S.SPEAKING, S.PAUSED, S.RECONNECTING} | _END,
    S.SPEAKING: {S.SPEAKING, S.LISTENING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,
    S.LISTENING: {S.SPEAKING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,
    S.PROCESSING: {S.SPEAKING, S.PAUSED, S.RECONNECTING} | _END,
    S.PAUSED: {S.PAUSED, S.LISTENING, S.ACTIVE, S.RECONNECTING, S.PROCESSING} | _END,
    S.RECONNECTING: {S.ACTIVE, S.PAUSED, S.RECONNECTING} | _END,
    S.ASKING: {S.SPEAKING, S.LISTENING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,  # legacy rows
    S.COMPLETED: set(),
    S.FAILED: set(),
    S.WITHDRAWN: set(),
    S.DECLINED: set(),
}

LOG_LIMIT = 50

_PUBLIC = {
    S.CREATED: "created", S.INVITED: "created", S.WAITING: "consent_pending", S.CONSENT: "consented",
    S.SETUP: "proctoring_setup", S.READY: "ready", S.ACTIVE: "interviewing", S.SPEAKING: "interviewing",
    S.LISTENING: "interviewing", S.PROCESSING: "interviewing", S.ASKING: "interviewing", S.PAUSED: "paused",
    S.RECONNECTING: "paused", S.COMPLETED: "completed", S.FAILED: "failed", S.WITHDRAWN: "candidate_withdrawn",
    S.DECLINED: "consent_declined",
}


class InvalidStateTransition(Exception):
    code = "invalid_state"

    def __init__(self, current: S, target: S):
        super().__init__(f"Cannot move interview from {current.value} to {target.value}")
        self.current, self.target = current, target


def public_phase(state: S | None) -> str:
    return _PUBLIC.get(state or S.CREATED, "created")


def is_terminal(state: S | None) -> bool:
    return state in TERMINAL


def can_transition(current: S | None, target: S) -> bool:
    return target in ALLOWED.get(current or S.CREATED, set())


def transition(conv, target: S, reason: str | None = None) -> None:
    current = conv.state or S.CREATED
    if not can_transition(current, target):
        raise InvalidStateTransition(current, target)
    if current == target and reason is None:
        return
    conv.state = target
    entry = {"from": current.value, "to": target.value, "at": datetime.now(timezone.utc).isoformat()}
    if reason:
        entry["reason"] = reason[:200]
    conv.state_log = (list(conv.state_log or []) + [entry])[-LOG_LIMIT:]


def advance_pre_start(conv, target: S) -> None:
    """Move a not-yet-started interview forward (invited/waiting/consent/setup/ready); never moves it backwards."""
    order = [S.CREATED, S.INVITED, S.WAITING, S.CONSENT, S.SETUP, S.READY]
    current = conv.state or S.CREATED
    if current in order and order.index(current) < order.index(target):
        transition(conv, target)
