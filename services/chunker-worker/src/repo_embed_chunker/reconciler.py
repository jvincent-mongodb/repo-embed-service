"""Orphan source-file artifact reconciliation, layered into this worker pool
(spec §7.3).

Artifacts older than the retention age whose IDs are not referenced by any
event still in the queue are deleted. Deletion is idempotent and safe to
re-run; an artifact is never deleted while a queued event still references
it. This complements — not replaces — the worker rule that consumed inputs
are deleted before the next pop.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger("repo_embed_chunker.reconciler")


def reconcile_source_artifacts(
    *, store, queue, queue_name: str, max_age_seconds: int, now: datetime | None = None
) -> int:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max_age_seconds)
    referenced = queue.referenced_artifact_ids(queue_name)
    removed = 0
    for artifact_id in store.find_source_artifacts_older_than(cutoff):
        if artifact_id in referenced:
            continue
        store.delete(artifact_id)
        removed += 1
    if removed:
        log.info("orphan_artifacts_removed", extra={"count": removed})
    return removed
