"""Bounded inference runner (spec §8).

Inference is CPU work: it must never run on the FastAPI event loop. A
dedicated ``ThreadPoolExecutor`` with ``max_workers == max_concurrent`` is
the service-side ceiling on concurrent model executions per instance —
``asyncio.to_thread`` on the default executor would be no capacity limit.
Requests beyond the ceiling await an executor slot, so the caller still
awaits its result (no fire-and-forget).

Batch size is bounded per request, and vector count and dimensions are
validated before results return to the handler, so an incompatible vector
never reaches Atlas (spec §8, §9.3).
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from .model import EmbeddingBackend, InferenceError

log = logging.getLogger("repo_embed_embedding.runner")


class BatchTooLargeError(Exception):
    def __init__(self, size: int, limit: int):
        super().__init__(
            f"batch of {size} texts exceeds the per-request limit of {limit}"
        )
        self.size = size
        self.limit = limit


class InferenceRunner:
    def __init__(
        self,
        backend: EmbeddingBackend,
        *,
        max_concurrent: int,
        max_batch: int,
    ):
        self._backend = backend
        self._max_concurrent = max_concurrent
        self._max_batch = max_batch
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent,
            thread_name_prefix="embed-inference",
        )

    @property
    def model_id(self) -> str:
        return self._backend.model_id

    @property
    def dimensions(self) -> int:
        return self._backend.dimensions

    @property
    def prompt_name(self) -> str | None:
        return getattr(self._backend, "prompt_name", None)

    @property
    def max_batch(self) -> int:
        return self._max_batch

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Await the vectors for ``texts``; raises BatchTooLargeError or
        InferenceError. Never returns without a result or an exception."""
        if len(texts) > self._max_batch:
            raise BatchTooLargeError(len(texts), self._max_batch)
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        vectors = await loop.run_in_executor(
            self._executor, self._backend.embed, list(texts)
        )
        self._validate(texts, vectors)
        log.info(
            "embed_completed",
            extra={
                "model": self._backend.model_id,
                "texts": len(texts),
                "duration_ms": round((time.monotonic() - started) * 1000, 1),
            },
        )
        return vectors

    def _validate(self, texts: list[str], vectors: list[list[float]]) -> None:
        """Vector count and dimensions must match before returning (spec §8).
        A mismatch is a backend defect — permanent, not retryable."""
        if len(vectors) != len(texts):
            raise InferenceError(
                f"backend returned {len(vectors)} vectors for {len(texts)} texts"
            )
        expected = self._backend.dimensions
        for vector in vectors:
            if len(vector) != expected:
                raise InferenceError(
                    f"backend returned a {len(vector)}-dimension vector; "
                    f"expected {expected} for model {self._backend.model_id}"
                )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)
