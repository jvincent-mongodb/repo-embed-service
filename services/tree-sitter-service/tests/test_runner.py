"""Parse runner tests (spec §3.3).

Cover: awaited structured outcomes, the bounded concurrency ceiling, and
keeping CPU-bound parsing off the event loop.
"""
from __future__ import annotations

import asyncio
import threading
import time

from repo_embed_treesitter.parser import ParseOutcome
from repo_embed_treesitter.runner import ParseRunner


class FakeParser:
    def __init__(self, *, latency: float = 0.0):
        self.latency = latency
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0
        self.parser_version = "test"
        self._lock = threading.Lock()

    def parse(self, *, path: str, content: str) -> ParseOutcome:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append(path)
            if self.latency:
                time.sleep(self.latency)
            return ParseOutcome(status="ok", language="python")
        finally:
            with self._lock:
                self.active -= 1


def run(coro):
    return asyncio.run(coro)


def test_parse_awaits_the_structured_outcome():
    parser = FakeParser()
    runner = ParseRunner(parser, max_concurrent=1)

    outcome = run(runner.parse(path="a.py", content="x = 1\n"))

    assert outcome.status == "ok"
    assert parser.calls == ["a.py"]


def test_concurrency_ceiling_bounds_parallel_parses():
    parser = FakeParser(latency=0.05)
    runner = ParseRunner(parser, max_concurrent=2)

    async def exercise():
        await asyncio.gather(
            *(runner.parse(path=f"f{i}.py", content="x") for i in range(6))
        )

    run(exercise())

    assert len(parser.calls) == 6
    assert parser.max_active <= 2


def test_parsing_does_not_block_the_event_loop():
    parser = FakeParser(latency=0.1)
    runner = ParseRunner(parser, max_concurrent=1)

    async def exercise():
        ticks = 0

        async def ticker():
            nonlocal ticks
            for _ in range(20):
                await asyncio.sleep(0.01)
                ticks += 1

        await asyncio.gather(runner.parse(path="a.py", content="x"), ticker())
        return ticks

    # The ticker keeps running while the 100ms CPU parse is in flight.
    assert run(exercise()) > 5


def test_shutdown_releases_executor():
    runner = ParseRunner(FakeParser(), max_concurrent=1)
    run(runner.parse(path="a.py", content="x"))

    runner.shutdown()

    try:
        run(runner.parse(path="a.py", content="x"))
        raised = False
    except RuntimeError:
        raised = True
    assert raised
