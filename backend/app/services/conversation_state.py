"""Interview (conversation) state machine.

Every change of Conversation.state goes through transition(), which rejects moves not listed in
ALLOWED and records each move in conversation.state_log (last 50), so a session can be reconstructed
after a refresh, network failure or instance restart.

    created -> invited -> waiting -> consent -> active -> speaking <-> listening -> processing -> speaking ...
                                                   any live state -> paused | reconnecting -> active
                                                   any non-terminal state -> completed | failed
"""
import logging
from datetime import datetime, timezone
from app.models import ConversationState as S

logger = logging.getLogger(__name__)

PRE_START = {S.CREATED, S.INVITED, S.WAITING, S.CONSENT}
LIVE = {S.ACTIVE, S.SPEAKING, S.LISTENING, S.PROCESSING, S.ASKING}
TERMINAL = {S.COMPLETED, S.FAILED}
_END = {S.COMPLETED, S.FAILED}

ALLOWED: dict[S, set[S]] = {
    S.CREATED: {S.INVITED, S.WAITING, S.CONSENT} | _END,
    S.INVITED: {S.INVITED, S.WAITING, S.CONSENT} | _END,
    S.WAITING: {S.WAITING, S.CONSENT} | _END,
    S.CONSENT: {S.CONSENT, S.ACTIVE} | _END,
    S.ACTIVE: {S.SPEAKING, S.PAUSED, S.RECONNECTING} | _END,
    S.SPEAKING: {S.SPEAKING, S.LISTENING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,
    S.LISTENING: {S.SPEAKING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,
    S.PROCESSING: {S.SPEAKING, S.PAUSED, S.RECONNECTING} | _END,
    S.PAUSED: {S.PAUSED, S.LISTENING, S.ACTIVE, S.RECONNECTING} | _END,
    S.RECONNECTING: {S.ACTIVE, S.PAUSED, S.RECONNECTING} | _END,
    S.ASKING: {S.SPEAKING, S.LISTENING, S.PROCESSING, S.PAUSED, S.RECONNECTING} | _END,  # legacy rows
    S.COMPLETED: set(),
    S.FAILED: set(),
}

LOG_LIMIT = 50


class InvalidStateTransition(Exception):
    code = "invalid_state"

    def __init__(self, current: S, target: S):
        super().__init__(f"Cannot move interview from {current.value} to {target.value}")
        self.current, self.target = current, target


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
    """Move a not-yet-started interview forward (invited/waiting/consent); never moves it backwards."""
    order = [S.CREATED, S.INVITED, S.WAITING, S.CONSENT]
    current = conv.state or S.CREATED
    if current in order and order.index(current) < order.index(target):
        transition(conv, target)
