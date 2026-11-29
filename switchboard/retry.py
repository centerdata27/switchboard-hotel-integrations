"""Retry with exponential backoff, honouring Retry-After from rate-limited APIs."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


class RetryableError(Exception):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class RetryLog:
    attempts: list[dict] = field(default_factory=list)


def with_retry(fn, *, attempts: int = 4, base_delay: float = 0.5, max_delay: float = 8.0,
               sleep=time.sleep, log: RetryLog | None = None, label: str = ""):
    """Call fn(); on RetryableError wait and try again, up to `attempts` times."""
    for i in range(1, attempts + 1):
        try:
            result = fn()
            if log is not None:
                log.attempts.append({"label": label, "attempt": i, "ok": True})
            return result
        except RetryableError as exc:
            delay = exc.retry_after if exc.retry_after is not None else min(max_delay, base_delay * 2 ** (i - 1))
            if log is not None:
                log.attempts.append({"label": label, "attempt": i, "ok": False, "error": str(exc), "wait_s": delay})
            if i == attempts:
                raise
            sleep(delay)
