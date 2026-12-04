"""Redis list queue: publish with LPUSH, workers consume with RPOP
(user decision; the spec leaves queue topology open in §14).

There is no broker-side acknowledgment with LPUSH/RPOP. The
one-item-in-flight bound comes from workers making their whole
consume -> process -> deliver cycle binding before popping the next item.
An item lost to a crashed worker is not redelivered by the broker; it is
covered by run-level retry, because the orchestrator never advances the
branch cursor until every dispatched file reaches a terminal state — a lost
item leaves the run's pending count uncovered and fails the run.

Messages are small: event ID, artifact UUID, event type, stage, and
routing/trace metadata — never the file payload (spec §7.3).
"""
from __future__ import annotations

import json

import redis

from .models import NewFileEvent


class RedisListEventQueue:
    def __init__(self, url: str, *, queue: str = "new_file", client=None):
        self._r = client if client is not None else redis.Redis.from_url(url)
        self._queue = queue

    def publish_new_file(self, event: NewFileEvent) -> None:
        self._r.lpush(self._queue, json.dumps(event.to_dict()))
