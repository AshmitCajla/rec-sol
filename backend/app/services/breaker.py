"""A small per-process circuit breaker for external providers (Gnani STT/TTS).

After N consecutive failures the provider is skipped for a cool-down, so candidates get the fallback (typed answers,
the browser's own voice) immediately instead of waiting on timeouts. One success closes it again.
"""
import time
from app.config import get_settings


class CircuitBreaker:
    def __init__(self, name: str):
        self.name = name
        self.failures = 0
        self.open_until = 0.0

    @property
    def is_open(self) -> bool:
        return time.monotonic() < self.open_until

    def success(self) -> None:
        self.failures = 0
        self.open_until = 0.0

    def failure(self) -> None:
        s = get_settings()
        self.failures += 1
        if self.failures >= max(1, s.provider_breaker_failures):
            self.open_until = time.monotonic() + s.provider_breaker_cooldown_seconds
            self.failures = 0

    def reset(self) -> None:
        self.success()

    def state(self) -> dict:
        return {"open": self.is_open, "failures": self.failures,
                "retry_in_seconds": max(0, round(self.open_until - time.monotonic(), 1))}
