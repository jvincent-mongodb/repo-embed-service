"""Run-state reporting for the worker completion contract.

The orchestrator waits for each dispatched file's terminal outcome before
advancing the branch cursor (see ``stores.py`` in the orchestrator service).
This pool owns terminal outcome reporting: success after the Atlas write is
durable, failure after bounded retries are exhausted.
"""
from __future__ import annotations

import logging

from pymongo.collection import Collection

log = logging.getLogger("repo_embed_embedder.state")

_MAX_FAILURES_KEPT = 50


def _doc_id(repository_id: str, branch: str) -> str:
    return f"{repository_id}|{branch}"


class MongoStateReporter:
    def __init__(self, collection: Collection):
        self._c = collection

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
            {"_id": _doc_id(repository_id, branch), "active_run.run_id": run_id},
            update,
        )
