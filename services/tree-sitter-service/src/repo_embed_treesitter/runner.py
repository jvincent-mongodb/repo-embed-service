"""Bounded parse runner (spec §3.3).

Parsing is CPU work: it must never run on the FastAPI event loop. A dedicated
``ThreadPoolExecutor`` with ``max_workers == max_concurrent`` bounds
concurrent parses per instance — ``asyncio.to_thread`` on the default
executor would be no capacity limit. Requests beyond the ceiling await an
executor slot, so the caller still awaits its structured parse response (the
chunker worker depends on that await, spec §3.4).
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from .parser import ParseOutcome

log = logging.getLogger("repo_embed_treesitter.runner")


class ParserLike:
    def parse(self, *, path: str, content: str) -> ParseOutcome: ...  # pragma: no cover


class ParseRunner:
    def __init__(self, parser: ParserLike, *, max_concurrent: int):
        self._parser = parser
        self._max_concurrent = max_concurrent
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent,
            thread_name_prefix="tree-sitter-parse",
        )

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    async def parse(self, *, path: str, content: str) -> ParseOutcome:
        """Await the parse outcome; always returns a ParseOutcome (per-file
        failures are reported in its status, never raised)."""
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        outcome = await loop.run_in_executor(
            self._executor, lambda: self._parser.parse(path=path, content=content)
        )
        log.info(
            "parse_completed",
            extra={
                "path": path,
                "status": outcome.status,
                "language": outcome.language,
                "sections": len(outcome.sections),
                "duration_ms": round((time.monotonic() - started) * 1000, 1),
            },
        )
        return outcome

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)
