"""Run orchestration (spec §3.1, §6).

Per run and per branch, in this order:

1. Acquire the branch lease (overlapping runs are prevented, spec §9.2).
2. Load and validate state; derive the effective inventory and diff it
   against the last successfully applied snapshot.
3. Purge Atlas chunks for removed inventory coverage — before any Git change
   comparison. A purge failure stops the branch with cursor and snapshot
   untouched (spec §6.1 step 3).
4. Fetch the branch and resolve the target commit.
5. Compute the work set from a direct tree comparison between the last
   successfully indexed commit and the target (initial index enumerates the
   whole tree; an unavailable prior commit or an unproducible comparison
   falls back to full reconciliation against the target tree, spec §6.1).
6. Delete stale chunks for deleted, modified, renamed-old, and newly
   excluded paths; then, for each eligible file, delete its existing chunks
   before publishing replacement work (spec §6.2, §6.3).
7. Store each eligible file as a UUID-backed source-file artifact and LPUSH a
   ``new_file`` event.
8. Wait for workers to report terminal per-file outcomes; advance the branch
   cursor and applied inventory snapshot only when everything succeeded.
"""
from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .changes import Change, ChangeKind
from .config import Config
from .inventory import (
    EffectiveInventory,
    effective_inventory,
    in_scope,
    removed_inventory_paths,
)
from .models import NewFileEvent, RunCounts, SourceFileArtifact
from .retries import with_retry
from .stores import ArtifactStore, ChunkStore, EventQueue, StateStore

log = logging.getLogger("repo_embed_orchestrator.orchestrator")

_MAX_SUMMARY_ITEMS = 50
_BINARY_SNIFF_BYTES = 8192


class OversizedFileError(Exception):
    pass


@dataclass
class BranchReport:
    branch: str
    status: str  # "success" | "noop" | "failed"
    detail: str = ""
    counts: RunCounts = field(default_factory=RunCounts)


@dataclass
class RunReport:
    run_id: str
    branches: list[BranchReport]

    @property
    def ok(self) -> bool:
        return all(b.status != "failed" for b in self.branches)


def _sanitize(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:300]


class Orchestrator:
    def __init__(
        self,
        *,
        config: Config,
        state: StateStore,
        chunks: ChunkStore,
        artifacts: ArtifactStore,
        events: EventQueue,
        git_factory,
    ):
        self._cfg = config
        self._state = state
        self._chunks = chunks
        self._artifacts = artifacts
        self._events = events
        self._git_factory = git_factory
        self._extensions = set(config.include_extensions)

    def run(self) -> RunReport:
        run_id = str(uuid.uuid4())
        branches = sorted(self._cfg.inventory.branches)
        log.info(
            "run_started",
            extra={
                "run_id": run_id,
                "repository_id": self._cfg.repository_id,
                "branches": branches,
            },
        )
        if self._cfg.concurrency > 1 and len(branches) > 1:
            # Branch jobs are independent; leases guard against overlap with
            # other runs. Each branch gets its own Git adapter instance.
            with ThreadPoolExecutor(
                max_workers=self._cfg.concurrency, thread_name_prefix="branch"
            ) as pool:
                reports = list(pool.map(lambda b: self._run_branch(b, run_id), branches))
        else:
            reports = [self._run_branch(b, run_id) for b in branches]
        report = RunReport(run_id=run_id, branches=reports)
        log.info(
            "run_finished",
            extra={
                "run_id": run_id,
                "ok": report.ok,
                "outcomes": {b.branch: b.status for b in reports},
            },
        )
        return report

    # -- per-branch flow ----------------------------------------------------

    def _run_branch(self, branch: str, run_id: str) -> BranchReport:
        repo = self._cfg.repository_id
        counts = RunCounts()
        ctx = {"run_id": run_id, "repository_id": repo, "branch": branch}
        if not self._state.acquire_lease(
            repo, branch, run_id, ttl_seconds=self._cfg.lease_ttl_seconds
        ):
            log.warning("branch_lease_unavailable", extra=ctx)
            return BranchReport(
                branch=branch,
                status="failed",
                detail="overlapping run holds the branch lease",
            )
        try:
            return self._run_branch_inner(branch, run_id, counts, ctx)
        except Exception as exc:
            log.exception("branch_run_error", extra=ctx)
            try:
                self._state.record_failure(
                    repo, branch, run_id, summary=_sanitize(exc), counts=counts.to_dict()
                )
            except Exception:
                log.exception("record_failure_error", extra=ctx)
            return BranchReport(
                branch=branch, status="failed", detail=_sanitize(exc), counts=counts
            )
        finally:
            self._state.release_lease(repo, branch, run_id)

    def _run_branch_inner(
        self, branch: str, run_id: str, counts: RunCounts, ctx: dict
    ) -> BranchReport:
        cfg = self._cfg
        repo = cfg.repository_id
        retries = cfg.retry.max_retries_per_job
        git = self._git_factory()

        new_inv = effective_inventory(cfg.inventory, branch)
        prior = self._state.get_branch_state(repo, branch)
        old_inv = (
            EffectiveInventory.from_dict(prior.applied_inventory)
            if prior and prior.applied_inventory
            else None
        )
        last = prior.last_successful_commit if prior else None

        # Step 1: inventory-removal purge BEFORE Git change comparison
        # (spec 6.1 steps 1-3). Idempotent; a failure stops the branch and
        # leaves cursor and snapshot untouched.
        purges = removed_inventory_paths(old_inv, new_inv)
        for spec in purges:
            removed = with_retry(
                lambda s=spec: self._chunks.purge_under(repo, branch, s.root, s.keep),
                max_retries=retries,
                what=f"inventory purge {spec.root}",
            )
            counts.deleted += 1
            log.info(
                "inventory_purge",
                extra={
                    **ctx,
                    "root": spec.root,
                    "keep": list(spec.keep),
                    "chunks_deleted": removed,
                },
            )

        # Step 2: resolve the target commit.
        target = with_retry(
            lambda: git.fetch_branch(branch), max_retries=retries, what=f"fetch {branch}"
        )
        ctx["prior_commit"] = last
        ctx["target_commit"] = target

        # Step 3: work set from a direct tree comparison (spec 6.1 steps 6-8).
        if last == target:
            if not purges:
                self._state.commit_success(
                    repo,
                    branch,
                    run_id,
                    commit=last,
                    applied_inventory=new_inv.to_dict(),
                    counts=counts.to_dict(),
                )
                log.info("branch_already_current", extra=ctx)
                return BranchReport(branch, "noop", "branch already current", counts)
            changes: list[Change] = []  # trees identical; only inventory changed
        elif last is None:
            entries = with_retry(
                lambda: git.list_files(target), max_retries=retries, what="list tree"
            )
            changes = [Change(ChangeKind.ADDED, e.path) for e in entries]
        elif not git.commit_exists(last):
            log.warning("prior_commit_unavailable_full_reconciliation", extra=ctx)
            return self._full_reconciliation(
                git=git,
                branch=branch,
                run_id=run_id,
                target=target,
                inv=new_inv,
                counts=counts,
                ctx=ctx,
            )
        else:
            try:
                changes = with_retry(
                    lambda: git.diff(last, target), max_retries=retries, what="tree diff"
                )
            except Exception:
                # A complete comparison cannot be produced: full reconciliation
                # prevents index drift (spec 6.1).
                log.exception("diff_failed_full_reconciliation", extra=ctx)
                return self._full_reconciliation(
                    git=git,
                    branch=branch,
                    run_id=run_id,
                    target=target,
                    inv=new_inv,
                    counts=counts,
                    ctx=ctx,
                )

        # Step 4: classify changes; delete stale chunks for deletions and for
        # changed files now excluded by inventory (spec 6.2).
        items: list[tuple[str, ChangeKind]] = []
        for change in changes:
            counts.discovered += 1
            path = change.path
            if change.kind is ChangeKind.DELETED:
                with_retry(
                    lambda p=path: self._chunks.delete_path(repo, branch, p),
                    max_retries=retries,
                    what=f"delete {path}",
                )
                counts.deleted += 1
                log.info("file_deleted", extra={**ctx, "source_path": path})
                continue
            if not in_scope(new_inv, path):
                with_retry(
                    lambda p=path: self._chunks.delete_path(repo, branch, p),
                    max_retries=retries,
                    what=f"purge excluded {path}",
                )
                counts.deleted += 1
                log.info("file_now_excluded", extra={**ctx, "source_path": path})
                continue
            if not self._extension_allowed(path):
                counts.skipped += 1
                continue
            items.append((path, change.kind))
        counts.included = len(items)

        report = self._dispatch_and_finalize(
            git=git,
            branch=branch,
            run_id=run_id,
            target=target,
            items=items,
            counts=counts,
            inv=new_inv,
            ctx=ctx,
        )
        if report.status == "success" and not purges and not items and counts.deleted == 0:
            report.status = "noop"
            report.detail = "branch already current"
        return report

    def _full_reconciliation(
        self, *, git, branch, run_id, target, inv, counts, ctx
    ) -> BranchReport:
        """Rebuild the work set from the target tree alone so the index
        cannot drift when a tree comparison is impossible (spec 6.1)."""
        repo = self._cfg.repository_id
        retries = self._cfg.retry.max_retries_per_job
        indexed = self._chunks.list_indexed_paths(repo, branch)
        entries = with_retry(
            lambda: git.list_files(target), max_retries=retries, what="list target tree"
        )
        counts.discovered += len(entries)
        eligible = [
            e.path
            for e in entries
            if in_scope(inv, e.path) and self._extension_allowed(e.path)
        ]
        keep = set(eligible)
        for path in sorted(indexed - keep):
            with_retry(
                lambda p=path: self._chunks.delete_path(repo, branch, p),
                max_retries=retries,
                what=f"reconcile delete {path}",
            )
            counts.deleted += 1
            log.info("reconcile_stale_deleted", extra={**ctx, "source_path": path})
        items = [
            (p, ChangeKind.MODIFIED if p in indexed else ChangeKind.ADDED)
            for p in eligible
        ]
        counts.included = len(items)
        return self._dispatch_and_finalize(
            git=git,
            branch=branch,
            run_id=run_id,
            target=target,
            items=items,
            counts=counts,
            inv=inv,
            ctx=ctx,
        )

    def _dispatch_and_finalize(
        self, *, git, branch, run_id, target, items, counts, inv, ctx
    ) -> BranchReport:
        repo = self._cfg.repository_id
        retries = self._cfg.retry.max_retries_per_job
        self._state.begin_run(
            repo, branch, run_id, target_commit=target, counts=counts.to_dict()
        )

        failures: list[tuple[str, str]] = []
        dispatched = 0
        for path, kind in items:
            try:
                # Delete existing chunks before publishing replacement work
                # (spec 3.1, 6.2, 6.3). Idempotent, so retries are safe.
                with_retry(
                    lambda p=path: self._chunks.delete_path(repo, branch, p),
                    max_retries=retries,
                    what=f"delete {path}",
                )
                content = with_retry(
                    lambda p=path: git.read_file(target, path),
                    max_retries=retries,
                    what=f"read {path}",
                )
                skip = self._skip_reason(path, content)
            except Exception as exc:
                failures.append((path, _sanitize(exc)))
                counts.failed += 1
                log.warning(
                    "file_dispatch_failed",
                    extra={**ctx, "source_path": path, "error": _sanitize(exc)},
                )
                continue
            if skip is not None:
                counts.skipped += 1
                counts.included -= 1
                log.info(
                    "file_skipped",
                    extra={**ctx, "source_path": path, "reason": skip},
                )
                continue
            artifact = SourceFileArtifact.create(
                run_id=run_id,
                repository_id=repo,
                branch=branch,
                source_path=path,
                source_commit=target,
                content=content,
            )
            event = NewFileEvent.create(
                artifact_id=artifact.artifact_id,
                run_id=run_id,
                repository_id=repo,
                branch=branch,
                source_path=path,
                source_commit=target,
            )
            try:
                with_retry(
                    lambda: self._artifacts.put_source_file(artifact),
                    max_retries=retries,
                    what=f"store artifact {path}",
                )
                with_retry(
                    lambda: self._events.publish_new_file(event),
                    max_retries=retries,
                    what=f"publish {path}",
                )
            except Exception as exc:
                failures.append((path, _sanitize(exc)))
                counts.failed += 1
                continue
            dispatched += 1
            if kind is ChangeKind.ADDED:
                counts.added += 1
            else:
                counts.updated += 1

        self._state.set_pending(repo, branch, run_id, dispatched)

        # Advance the cursor only after all required work succeeds (spec
        # 6.2/6.3). Workers report terminal per-file outcomes via the state
        # store; see stores.py for the completion contract.
        result = self._state.wait_for_completion(
            repo,
            branch,
            run_id,
            poll_seconds=self._cfg.completion.poll_seconds,
            timeout_seconds=self._cfg.completion.timeout_seconds,
        )
        if result.timed_out:
            failures.append(("__run__", "timed out waiting for workers to finish"))
        all_failures = failures + [(p, "worker reported failure") for p in result.failed_files]
        if all_failures:
            counts.failed += len(result.failed_files)
            summary = "; ".join(f"{p}: {e}" for p, e in all_failures[:_MAX_SUMMARY_ITEMS])
            self._state.record_failure(
                repo, branch, run_id, summary=summary, counts=counts.to_dict()
            )
            log.error("branch_run_failed", extra={**ctx, "summary": summary})
            return BranchReport(branch, "failed", summary, counts)

        self._state.commit_success(
            repo,
            branch,
            run_id,
            commit=target,
            applied_inventory=inv.to_dict(),
            counts=counts.to_dict(),
        )
        log.info("branch_run_succeeded", extra={**ctx, **counts.to_dict()})
        return BranchReport(branch, "success", counts=counts)

    # -- eligibility ---------------------------------------------------------

    def _extension_allowed(self, path: str) -> bool:
        name = path.rsplit("/", 1)[-1]
        if "." not in name:
            return False
        return ("." + name.rsplit(".", 1)[-1].lower()) in self._extensions

    def _skip_reason(self, path: str, content: bytes) -> str | None:
        """Content-level skip/error policy (spec 6.2): empty, binary, and
        over-limit files are skipped (or fail, per oversized_policy) and the
        outcome is recorded."""
        if not content:
            return "empty"
        if self._cfg.max_file_bytes is not None and len(content) > self._cfg.max_file_bytes:
            if self._cfg.oversized_policy == "error":
                raise OversizedFileError(
                    f"{path} exceeds max_file_bytes "
                    f"({len(content)} > {self._cfg.max_file_bytes})"
                )
            return "oversized"
        if b"\x00" in content[:_BINARY_SNIFF_BYTES]:
            return "binary"
        return None
