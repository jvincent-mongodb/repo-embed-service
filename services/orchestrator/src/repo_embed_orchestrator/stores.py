"""Store contracts used by the orchestrator (spec §3.6, §3.7, §9).

The orchestrator core depends only on these protocols; the MongoDB/Redis
implementations live in ``mongo.py`` and ``redis_queue.py`` and are wired up
in ``cli.py``. Tests use in-memory fakes.

Worker completion contract: after dispatch, the orchestrator waits for the
run's ``active_run.pending`` count to be covered by ``completed + failed``.
Workers (chunker/embedding pools) report each source file's terminal outcome
via ``record_file_outcome``. The orchestrator advances the branch cursor only
when every dispatched file reached a successful terminal state (spec §6.2,
§6.3).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .models import NewFileEvent, SourceFileArtifact


@dataclass
class BranchState:
    repository_id: str
    branch: str
    last_successful_commit: str | None = None
    applied_inventory: dict | None = None
    last_successful_run_at: datetime | None = None
    run_status: str | None = None
    active_target_commit: str | None = None


@dataclass
class WaitResult:
    completed: bool
    timed_out: bool = False
    failed_files: list[str] = field(default_factory=list)


class StateStore(Protocol):
    def get_branch_state(self, repository_id: str, branch: str) -> BranchState | None: ...

    def acquire_lease(
        self, repository_id: str, branch: str, run_id: str, *, ttl_seconds: int
    ) -> bool:
        """Lease prevents overlapping jobs from advancing the same branch
        concurrently (spec §9.2). Expiry lets a terminated run's lease be
        recovered by a later run."""
        ...

    def release_lease(self, repository_id: str, branch: str, run_id: str) -> None: ...

    def begin_run(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        target_commit: str,
        counts: dict,
    ) -> None: ...

    def set_pending(
        self, repository_id: str, branch: str, run_id: str, pending: int
    ) -> None: ...

    def record_file_outcome(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        source_path: str,
        *,
        ok: bool,
        error: str | None = None,
    ) -> None:
        """Called by worker pools when a source file reaches a terminal state
        for this run."""
        ...

    def wait_for_completion(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        poll_seconds: float,
        timeout_seconds: int,
    ) -> WaitResult: ...

    def commit_success(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        commit: str,
        applied_inventory: dict,
        counts: dict,
    ) -> None:
        """Advance the branch cursor and applied inventory snapshot. Called
        only after all required purge and indexing work succeeded."""
        ...

    def record_failure(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        summary: str,
        counts: dict,
    ) -> None:
        """Record a failed run. Must not move the cursor or the applied
        inventory snapshot."""
        ...


class ChunkStore(Protocol):
    def delete_path(self, repository_id: str, branch: str, source_path: str) -> int: ...

    def purge_under(
        self, repository_id: str, branch: str, root: str, keep: tuple[str, ...] = ()
    ) -> int:
        """Delete all chunks at ``root`` or beneath it (segment-safe), except
        anything under a ``keep`` subroot. Idempotent."""
        ...

    def list_indexed_paths(self, repository_id: str, branch: str) -> set[str]: ...


class ArtifactStore(Protocol):
    def put_source_file(self, artifact: SourceFileArtifact) -> None: ...


class EventQueue(Protocol):
    def publish_new_file(self, event: NewFileEvent) -> None: ...
