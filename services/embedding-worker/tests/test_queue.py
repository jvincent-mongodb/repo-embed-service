"""Redis list queue tests.

Cover: empty blocking waits surface as None across redis-py versions
(redis-py >= 6 raises TimeoutError on an expired BRPOP; older versions
return None), and payload decoding.
"""
from __future__ import annotations

import redis.exceptions

from repo_embed_embedder.queue import RedisListQueue


class StubRedis:
    def __init__(self, brpop_result):
        self.brpop_result = brpop_result
        self.pushed: list = []

    def brpop(self, keys, *, timeout):
        if isinstance(self.brpop_result, Exception):
            raise self.brpop_result
        return self.brpop_result

    def lpush(self, queue, payload):
        self.pushed.append((queue, payload))

    def lrange(self, queue, start, end):
        return []


def test_expired_brpop_returns_none_on_new_redis_py():
    queue = RedisListQueue("redis://unused", client=StubRedis(redis.exceptions.TimeoutError()))

    assert queue.pop_blocking("new_chunk", timeout=5) is None


def test_empty_brpop_returns_none_on_old_redis_py():
    queue = RedisListQueue("redis://unused", client=StubRedis(None))

    assert queue.pop_blocking("new_chunk", timeout=5) is None


def test_item_is_decoded():
    queue = RedisListQueue(
        "redis://unused", client=StubRedis((b"new_chunk", b'{"event_id": "e1"}'))
    )

    assert queue.pop_blocking("new_chunk", timeout=5) == {"event_id": "e1"}
