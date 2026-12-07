"""Embedding worker: the binding consume -> embed -> write -> report cycle
(spec §3.5, §7.3, §8, §9).

One binding cycle per event, in order:
1. ``BRPOP`` a ``new_chunk`` event (one in flight per worker, spec §8).
2. Fetch the chunk artifact by UUID.
3. Call the embedding service and await the vectors — batches are bounded by
   the configured batch size, one in-flight request at a time.
4. Write the chunk + embedding records to Atlas (idempotent upserts keyed by
   deterministic IDs).
5. Report the file's terminal outcome via ``record_file_outcome``.
6. Delete the consumed chunk artifact.
Only then is the next event popped.

Transient failures are retried in place (bounded). On terminal failure the
worker reports ``record_file_outcome(ok=False)`` — the run fails, the branch
cursor is not advanced, and the retried run re-dispatches the file — and
deletes the input artifact (orphan reconciliation covers anything left).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Protocol

from .config import EmbedderConfig
from .models import build_chunk_records
from .retries import with_retry

log = logging.getLogger("repo_embed_embedder.worker")


class Queue(Protocol):
    def pop_blocking(self, queue: str, *, timeout: int) -> dict | None: ...
    def referenced_artifact_ids(self, queue: str) -> set[str]: ...


class ArtifactStore(Protocol):
    def get_chunk_artifact(self, artifact_id: str) -> dict | None: ...
    def delete(self, artifact_id: str) -> None: ...
    def find_chunk_artifacts_older_than(self, cutoff) -> list[str]: ...


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> "EmbedResult-like": ...


class ChunkWriter(Protocol):
    def write_chunks(self, docs: list[dict]) -> int: ...


class StateReporter(Protocol):
    def record_file_outcome(
        self, repository_id: str, branch: str, run_id: str, source_path: str,
        *, ok: bool, error: str | None = None,
    ) -> None: ...


def _sanitize(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:300]


class EmbedderWorker:
    def __init__(
        self,
        *,
        config: EmbedderConfig,
        queue: Queue,
        store: ArtifactStore,
        embedder: Embedder,
        writer: ChunkWriter,
        state: StateReporter,
    ):
        self._cfg = config
        self._queue = queue
        self._store = store
        self._embedder = embedder
        self._writer = writer
        self._state = state
        self._last_gc = 0.0

    # -- loop ----------------------------------------------------------------

    def run_forever(self, stop: threading.Event) -> None:
        log.info("embedder_started", extra={"queue": self._cfg.redis.new_chunk_queue})
        while not stop.is_set():
            self.run_once(timeout=self._cfg.worker.brpop_timeout_seconds)

    def run_once(self, *, timeout: int) -> bool:
        """One binding cycle. Returns True if an event was processed."""
        event = self._queue.pop_blocking(self._cfg.redis.new_chunk_queue, timeout=timeout)
        if event is None:
            self._maybe_gc()
            return False
        self.process_event(event)
        return True

    # -- one event ------------------------------------------------------------

    def process_event(self, event: dict) -> None:
        retries = self._cfg.retry.max_retries
        ctx = {
            "run_id": event.get("run_id"),
            "repository_id": event.get("repository_id"),
            "branch": event.get("branch"),
            "source_path": event.get("source_path"),
            "artifact_id": event.get("artifact_id"),
        }
        log.info("new_chunk_received", extra=ctx)

        artifact = with_retry(
            lambda: self._store.get_chunk_artifact(event["artifact_id"]),
            max_retries=retries,
            what=f"fetch artifact {event.get('artifact_id')}",
        )
        if artifact is None:
            # Nothing to embed; fail the file so the run fails and retries
            # rather than hanging with an uncovered pending count.
            self._report(event, ok=False, error="chunk artifact missing")
            return

        chunks = artifact.get("chunks") or []
        try:
            if chunks:
                vectors, model, dimensions = self._embed_all(
                    [chunk["content"] for chunk in chunks], retries
                )
                docs = build_chunk_records(
                    artifact, vectors, model=model, dimensions=dimensions
                )
                with_retry(
                    lambda: self._writer.write_chunks(docs),
                    max_retries=retries,
                    what=f"write chunks {artifact['source_path']}",
                )
            # A zero-chunk file has nothing to embed or write; it still owes
            # the run exactly one terminal outcome (completion contract).
        except Exception as exc:
            log.exception("embed_failed", extra=ctx)
            self._report(event, ok=False, error=_sanitize(exc))
            self._delete_quietly(event["artifact_id"], ctx)
            return

        # The write is durable: report terminal success, then delete the
        # consumed input before the next pop (spec §7.3, §8).
        self._report(event, ok=True)
        self._delete_quietly(event["artifact_id"], ctx)
        log.info("file_embedded", extra={**ctx, "chunks": len(chunks)})

    # -- helpers ---------------------------------------------------------------

    def _embed_all(self, texts: list[str], retries: int):
        """Await vectors for all chunk texts in bounded batches — one
        in-flight request at a time (spec §8)."""
        batch_size = self._cfg.embed_batch_size
        vectors: list[list[float]] = []
        model = ""
        dimensions = 0
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            result = with_retry(
                lambda b=batch: self._embedder.embed(b),
                max_retries=retries,
                what=f"embed batch of {len(batch)}",
            )
            vectors.extend(result.vectors)
            model, dimensions = result.model, result.dimensions
        return vectors, model, dimensions

    def _report(self, event: dict, *, ok: bool, error: str | None = None) -> None:
        try:
            self._state.record_file_outcome(
                event["repository_id"],
                event["branch"],
                event["run_id"],
                event.get("source_path", ""),
                ok=ok,
                error=error,
            )
        except Exception:
            log.exception("record_outcome_failed", extra={"event": event.get("event_id")})

    def _delete_quietly(self, artifact_id: str, ctx: dict) -> None:
        try:
            with_retry(
                lambda: self._store.delete(artifact_id),
                max_retries=self._cfg.retry.max_retries,
                what=f"delete artifact {artifact_id}",
            )
        except Exception:
            # Orphan reconciliation removes it later (spec §7.3).
            log.exception("artifact_delete_failed", extra=ctx)

    def _maybe_gc(self) -> None:
        from .reconciler import reconcile_chunk_artifacts

        now = time.monotonic()
        if now - self._last_gc < self._cfg.worker.gc_interval_seconds:
            return
        self._last_gc = now
        try:
            reconcile_chunk_artifacts(
                store=self._store,
                queue=self._queue,
                queue_name=self._cfg.redis.new_chunk_queue,
                max_age_seconds=self._cfg.worker.gc_artifact_max_age_seconds,
            )
        except Exception:
            log.exception("gc_failed")
