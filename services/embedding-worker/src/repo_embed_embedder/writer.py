"""Atlas chunk-record writer (spec §8, §9.1).

Writes are idempotent upserts keyed by the deterministic chunk ``_id``, so a
redelivered event or a retried run never duplicates a file's chunks. Bulk
writes are bounded to ``BULK_WRITE_LIMIT`` operations per call; transient
Atlas errors are retried with backoff by the worker's bounded retry.
"""
from __future__ import annotations

import logging

from pymongo import ReplaceOne
from pymongo.collection import Collection

log = logging.getLogger("repo_embed_embedder.writer")

BULK_WRITE_LIMIT = 100


class MongoChunkWriter:
    def __init__(self, collection: Collection):
        self._c = collection

    def write_chunks(self, docs: list[dict]) -> int:
        written = 0
        for start in range(0, len(docs), BULK_WRITE_LIMIT):
            batch = docs[start : start + BULK_WRITE_LIMIT]
            self._c.bulk_write(
                [
                    ReplaceOne({"_id": doc["_id"]}, doc, upsert=True)
                    for doc in batch
                ],
                ordered=False,
            )
            written += len(batch)
        if written:
            log.info(
                "chunks_written",
                extra={"count": written, "source_path": docs[0].get("source_path")},
            )
        return written
