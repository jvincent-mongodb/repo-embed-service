"""Redis list queues: ``BRPOP`` to consume, ``LPUSH`` to publish.

No broker-side acknowledgment exists with list queues. The one-item-in-flight
bound is enforced by the worker loop, which never pops the next event until
the current event's output is durable (published downstream) and the consumed
input artifact is deleted.
"""
from __future__ import annotations

import json

import redis


class RedisListQueue:
    def __init__(self, url: str, *, client=None):
        self._r = client if client is not None else redis.Redis.from_url(url)

    def pop_blocking(self, queue: str, *, timeout: int) -> dict | None:
        try:
            item = self._r.brpop([queue], timeout=timeout)
        except redis.exceptions.TimeoutError:
            # redis-py >= 6 races the client-side socket read against the
            # server-side BRPOP timeout and raises TimeoutError when the wait
            # expires empty; older versions return None. Both mean "no item
            # arrived within the timeout".
            return None
        if item is None:
            return None
        _, payload = item
        return json.loads(payload)

    def publish(self, queue: str, message: dict) -> None:
        self._r.lpush(queue, json.dumps(message))

    def referenced_artifact_ids(self, queue: str) -> set[str]:
        """Artifact IDs referenced by events still sitting in the queue. Used
        by orphan reconciliation so it never deletes an artifact a queued
        event still points at (spec §7.3)."""
        referenced: set[str] = set()
        for raw in self._r.lrange(queue, 0, -1):
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            artifact_id = message.get("artifact_id")
            if artifact_id:
                referenced.add(artifact_id)
        return referenced
