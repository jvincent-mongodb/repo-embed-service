"""MongoDB Atlas-backed store implementations (spec §6, §7.3, §9).

Collections: the chunk collection, the run-state collection, and the
intermediate artifact store as a dedicated collection in the same Atlas
deployment (the spec's configurable default, §4).

Note: the Atlas Vector Search index over the embedding field is managed by
Atlas search-index tooling at deploy time, not via pymongo; its dimensions
and similarity metric must match the embedding model (spec §9.3, §11.14).
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from pymongo import ASCENDING, ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from .models import SourceFileArtifact
from .stores import BranchState, WaitResult

_MAX_FAILURES_KEPT = 50


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _doc_id(repository_id: str, branch: str) -> str:
    return f"{repository_id}|{branch}"


def _within_filter(field: str, root: str) -> list[dict]:
    """Match ``root`` itself or anything beneath it on complete path-segment
    boundaries (never raw string prefixes)."""
    return [{field: root}, {field: {"$regex": "^" + re.escape(root) + "/"}}]


class MongoChunkStore:
    def __init__(self, collection: Collection):
        self._c = collection

    def ensure_indexes(self) -> None:
        # Efficient deletion/lookup by repository, branch, and source path
        # (spec §9.3). Chunk-identity uniqueness is owned by the writer side.
        self._c.create_index(
            [("repository_id", ASCENDING), ("branch", ASCENDING), ("source_path", ASCENDING)],
            name="repo_branch_path",
        )

    def delete_path(self, repository_id: str, branch: str, source_path: str) -> int:
        result = self._c.delete_many(
            {"repository_id": repository_id, "branch": branch, "source_path": source_path}
        )
        return result.deleted_count

    def purge_under(
        self, repository_id: str, branch: str, root: str, keep: tuple[str, ...] = ()
    ) -> int:
        filt: dict = {
            "repository_id": repository_id,
            "branch": branch,
            "$or": _within_filter("source_path", root),
        }
        if keep:
            filt["$and"] = [
                {"$nor": _within_filter("source_path", sub)} for sub in keep
            ]
        return self._c.delete_many(filt).deleted_count

    def list_indexed_paths(self, repository_id: str, branch: str) -> set[str]:
        return set(
            self._c.distinct("source_path", {"repository_id": repository_id, "branch": branch})
        )


class MongoArtifactStore:
    """UUID-addressable source-file artifacts (spec §7.3). Documents are
    immutable; consumers delete them once downstream output is durable, and
    orphan cleanup reconciles anything left behind."""

    def __init__(self, collection: Collection):
        self._c = collection

    def ensure_indexes(self) -> None:
        self._c.create_index([("run_id", ASCENDING)], name="by_run")
        self._c.create_index(
            [("repository_id", ASCENDING), ("branch", ASCENDING), ("source_path", ASCENDING)],
            name="by_source",
        )

    def put_source_file(self, artifact: SourceFileArtifact) -> None:
        self._c.insert_one(
            {
                "_id": artifact.artifact_id,
                "kind": "source_file",
                "artifact_id": artifact.artifact_id,
                "run_id": artifact.run_id,
                "repository_id": artifact.repository_id,
                "branch": artifact.branch,
                "source_path": artifact.source_path,
                "source_file": artifact.source_file,
                "source_commit": artifact.source_commit,
                "content": artifact.content,
                "content_hash": artifact.content_hash,
                "created_at": artifact.created_at,
            }
        )


class MongoStateStore:
    """Per-(repository_id, branch) run state with lease-based overlap
    protection (spec §9.2)."""

    def __init__(self, collection: Collection):
        self._c = collection

    def ensure_indexes(self) -> None:
        self._c.create_index(
            [("repository_id", ASCENDING), ("branch", ASCENDING)],
            name="repo_branch",
            unique=True,
        )

    def get_branch_state(self, repository_id: str, branch: str) -> BranchState | None:
        doc = self._c.find_one({"_id": _doc_id(repository_id, branch)})
        if doc is None:
            return None
        return BranchState(
            repository_id=repository_id,
            branch=branch,
            last_successful_commit=doc.get("last_successful_commit"),
            applied_inventory=doc.get("applied_inventory"),
            last_successful_run_at=doc.get("last_successful_run_at"),
            run_status=doc.get("run_status"),
            active_target_commit=doc.get("active_target_commit"),
        )

    def acquire_lease(
        self, repository_id: str, branch: str, run_id: str, *, ttl_seconds: int
    ) -> bool:
        now = _utcnow()
        filt = {
            "_id": _doc_id(repository_id, branch),
            "$or": [
                {"lease_expires_at": {"$lt": now}},
                {"lease_expires_at": {"$exists": False}},
                {"lease_owner": run_id},
            ],
        }
        update = {
            "$set": {
                "repository_id": repository_id,
                "branch": branch,
                "lease_owner": run_id,
                "lease_expires_at": now + timedelta(seconds=ttl_seconds),
            }
        }
        try:
            doc = self._c.find_one_and_update(
                filt, update, upsert=True, return_document=ReturnDocument.AFTER
            )
        except DuplicateKeyError:
            return False
        return doc is not None and doc.get("lease_owner") == run_id

    def release_lease(self, repository_id: str, branch: str, run_id: str) -> None:
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch), "lease_owner": run_id},
            {"$unset": {"lease_owner": "", "lease_expires_at": ""}},
        )

    def begin_run(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        target_commit: str,
        counts: dict,
    ) -> None:
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch)},
            {
                "$set": {
                    "repository_id": repository_id,
                    "branch": branch,
                    "run_status": "in_progress",
                    "active_target_commit": target_commit,
                    "last_run_id": run_id,
                    "counts": counts,
                    "active_run": {
                        "run_id": run_id,
                        "target_commit": target_commit,
                        "pending": 0,
                        "completed": 0,
                        "failed": 0,
                        "failures": [],
                    },
                }
            },
            upsert=True,
        )

    def set_pending(
        self, repository_id: str, branch: str, run_id: str, pending: int
    ) -> None:
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch), "active_run.run_id": run_id},
            {"$set": {"active_run.pending": pending}},
        )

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
        update: dict = {
            "$inc": {"active_run.completed" if ok else "active_run.failed": 1}
        }
        if not ok:
            update["$push"] = {
                "active_run.failures": {
                    "$each": [{"path": source_path, "error": (error or "")[:300]}],
                    "$slice": -_MAX_FAILURES_KEPT,
                }
            }
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch), "active_run.run_id": run_id}, update
        )

    def wait_for_completion(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        poll_seconds: float,
        timeout_seconds: int,
    ) -> WaitResult:
        deadline = time.monotonic() + timeout_seconds
        while True:
            doc = self._c.find_one(
                {"_id": _doc_id(repository_id, branch)}, {"active_run": 1}
            )
            active = (doc or {}).get("active_run") or {}
            if active.get("run_id") == run_id:
                completed = active.get("completed", 0)
                failed = active.get("failed", 0)
                pending = active.get("pending", 0)
                if completed + failed >= pending:
                    return WaitResult(
                        completed=failed == 0,
                        failed_files=[f["path"] for f in active.get("failures", [])],
                    )
            if time.monotonic() >= deadline:
                return WaitResult(completed=False, timed_out=True)
            time.sleep(poll_seconds)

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
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch)},
            {
                "$set": {
                    "repository_id": repository_id,
                    "branch": branch,
                    "last_successful_commit": commit,
                    "applied_inventory": applied_inventory,
                    "last_successful_run_at": _utcnow(),
                    "run_status": "success",
                    "last_run_id": run_id,
                    "counts": counts,
                },
                "$unset": {"active_run": "", "active_target_commit": ""},
            },
            upsert=True,
        )

    def record_failure(
        self,
        repository_id: str,
        branch: str,
        run_id: str,
        *,
        summary: str,
        counts: dict,
    ) -> None:
        self._c.update_one(
            {"_id": _doc_id(repository_id, branch)},
            {
                "$set": {
                    "repository_id": repository_id,
                    "branch": branch,
                    "run_status": "failed",
                    "failure_summary": summary[:1000],
                    "last_run_id": run_id,
                    "counts": counts,
                },
                "$unset": {"active_run": "", "active_target_commit": ""},
            },
            upsert=True,
        )
