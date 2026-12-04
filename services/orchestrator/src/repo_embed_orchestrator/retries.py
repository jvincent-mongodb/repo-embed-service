"""Bounded retry for transient failures (spec §5, §10).

Transient Git, Atlas, and network failures are retried at most
``max_retries`` times after the initial attempt (four attempts total, and the
config schema caps ``max_retries`` at 3). Permanent failures fail fast.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Callable, TypeVar

log = logging.getLogger("repo_embed_orchestrator.retries")

T = TypeVar("T")

# Exception class-name set avoids importing pymongo/redis here (keeps the
# core importable in tests without the drivers installed).
_TRANSIENT_CLASS_NAMES = {
    "AutoReconnect",
    "NetworkTimeout",
    "ConnectionFailure",
    "ExecutionTimeout",
    "ServerSelectionTimeoutError",
    "ConnectionError",   # builtin and redis.exceptions
    "TimeoutError",      # builtin and redis.exceptions
}

_MESSAGE_HINTS = (
    "timed out",
    "timeout",
    "connection reset",
    "temporarily unavailable",
    "try again",
    "eof",
)


def is_transient_error(exc: BaseException) -> bool:
    if getattr(exc, "transient", False):
        return True
    if type(exc).__name__ in _TRANSIENT_CLASS_NAMES:
        return True
    message = str(exc).lower()
    return any(hint in message for hint in _MESSAGE_HINTS)


def with_retry(
    fn: Callable[[], T],
    *,
    max_retries: int,
    what: str,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    is_transient: Callable[[BaseException], bool] = is_transient_error,
) -> T:
    """Run ``fn``, retrying transient failures up to ``max_retries`` times
    after the initial attempt, with exponential backoff and jitter."""
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            if attempt >= max_retries or not is_transient(exc):
                raise
            delay = min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0, 0.5)
            log.warning(
                "transient_failure_retrying",
                extra={"what": what, "attempt": attempt + 1, "delay_seconds": delay},
            )
            time.sleep(delay)
            attempt += 1
