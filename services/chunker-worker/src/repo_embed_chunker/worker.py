"""Chunker worker: the binding consume -> parse -> chunk -> publish cycle
(spec §3.4, §7.2, §7.3).

One binding cycle per event, in order:
1. ``BRPOP`` a ``new_file`` event.
2. Fetch the source-file artifact by UUID.
3. Call the Tree-sitter service and await the parse response.
4. Post-process sections into embedding-ready chunks (logical-section
   chunking with configured size/overlap policy; deterministic text fallback
   for unsupported or unparseable files).
5. Store the chunk artifact under a new UUID.
6. ``LPUSH`` exactly one ``new_chunk`` event for the file.
7. Delete the consumed source-file artifact.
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

from .chunker import plan_chunks
from .config import ChunkerConfig
from .models import ChunkArtifact, new_chunk_event
from .retries import with_retry
from .tokens import HeuristicTokenCounter, TokenCounter

log = logging.getLogger("repo_embed_chunker.worker")


class Queue(Protocol):
    def pop_blocking(self, queue: str, *, timeout: int) -> dict | None: ...
    def publish(self, queue: str, message: dict) -> None: ...
    def referenced_artifact_ids(self, queue: str) -> set[str]: ...


class ArtifactStore(Protocol):
    def get_source_file(self, artifact_id: str) -> dict | None: ...
    def put_chunk_artifact(self, artifact: dict) -> None: ...
    def delete(self, artifact_id: str) -> None: ...
    def find_source_artifacts_older_than(self, cutoff) -> list[str]: ...


class Parser(Protocol):
    def parse(self, *, path: str, content: str) -> "ParseOutcome-like": ...


class StateReporter(Protocol):
    def record_file_outcome(
        self, repository_id: str, branch: str, run_id: str, source_path: str,
        *, ok: bool, error: str | None = None,
    ) -> None: ...


def _sanitize(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:300]


class ChunkerWorker:
    def __init__(
        self,
        *,
        config: ChunkerConfig,
        queue: Queue,
        store: ArtifactStore,
        parser: Parser,
        state: StateReporter,
        counter: TokenCounter | None = None,
    ):
        self._cfg = config
        self._queue = queue
        self._store = store
        self._parser = parser
        self._state = state
        self._counter = counter or HeuristicTokenCounter()
        self._last_gc = 0.0

    # -- loop ----------------------------------------------------------------

    def run_forever(self, stop: threading.Event) -> None:
        log.info("chunker_started", extra={"queue": self._cfg.redis.new_file_queue})
        while not stop.is_set():
            self.run_once(timeout=self._cfg.worker.brpop_timeout_seconds)

    def run_once(self, *, timeout: int) -> bool:
        """One binding cycle. Returns True if an event was processed."""
        event = self._queue.pop_blocking(self._cfg.redis.new_file_queue, timeout=timeout)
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
        log.info("new_file_received", extra=ctx)

        artifact = with_retry(
            lambda: self._store.get_source_file(event["artifact_id"]),
            max_retries=retries,
            what=f"fetch artifact {event.get('artifact_id')}",
        )
        if artifact is None:
            # Nothing to chunk; fail the file so the run fails and retries
            # rather than hanging with an uncovered pending count.
            self._report(event, ok=False, error="source artifact missing")
            return

        # UTF-8 decode is the only documented normalization of source text.
        content = bytes(artifact["content"]).decode("utf-8", errors="replace")
        try:
            outcome = with_retry(
                lambda: self._parser.parse(path=artifact["source_path"], content=content),
                max_retries=retries,
                what=f"parse {artifact['source_path']}",
            )
            sections = outcome.sections if outcome.status == "ok" else None
            chunks, strategy = plan_chunks(
                content,
                sections,
                max_tokens=self._cfg.chunking.max_tokens,
                overlap_tokens=self._cfg.chunking.overlap_tokens,
                counter=self._counter,
            )
            chunk_artifact = ChunkArtifact.create(
                run_id=event["run_id"],
                repository_id=event["repository_id"],
                branch=event["branch"],
                source_path=artifact["source_path"],
                source_commit=event["source_commit"],
                language=outcome.language,
                grammar_version=outcome.grammar_version,
                parser_version=outcome.parser_version,
                parser_status=outcome.status,
                strategy=strategy,
                chunks=chunks,
                source_hash=artifact.get("content_hash", ""),
            ).to_dict()
            with_retry(
                lambda: self._store.put_chunk_artifact(chunk_artifact),
                max_retries=retries,
                what=f"store chunk artifact {artifact['source_path']}",
            )
            # Exactly one new_chunk event per source file (completion contract).
            event_out = new_chunk_event(
                artifact_id=chunk_artifact["artifact_id"],
                run_id=event["run_id"],
                repository_id=event["repository_id"],
                branch=event["branch"],
                source_path=artifact["source_path"],
                source_commit=event["source_commit"],
                chunk_count=len(chunks),
            )
            with_retry(
                lambda: self._queue.publish(self._cfg.redis.new_chunk_queue, event_out),
                max_retries=retries,
                what=f"publish new_chunk {artifact['source_path']}",
            )
        except Exception as exc:
            log.exception("chunk_failed", extra=ctx)
            self._report(event, ok=False, error=_sanitize(exc))
            self._delete_quietly(event["artifact_id"], ctx)
            return

        # Output is durable and the next-stage event is published; delete the
        # consumed input before the next pop (spec §7.3).
        self._delete_quietly(event["artifact_id"], ctx)
        log.info(
            "file_chunked",
            extra={**ctx, "chunks": len(chunks), "strategy": strategy,
                   "parser_status": outcome.status},
        )

    # -- helpers ---------------------------------------------------------------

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
        from .reconciler import reconcile_source_artifacts

        now = time.monotonic()
        if now - self._last_gc < self._cfg.worker.gc_interval_seconds:
            return
        self._last_gc = now
        try:
            reconcile_source_artifacts(
                store=self._store,
                queue=self._queue,
                queue_name=self._cfg.redis.new_file_queue,
                max_age_seconds=self._cfg.worker.gc_artifact_max_age_seconds,
            )
        except Exception:
            log.exception("gc_failed")
