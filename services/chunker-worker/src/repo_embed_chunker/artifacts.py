"""MongoDB-backed intermediate artifact store access for the chunker
(spec §3.6, §7.3): fetch source-file artifacts by UUID, store chunk
artifacts, delete consumed inputs, and find orphans for reconciliation.
"""
from __future__ import annotations

from datetime import datetime, timezone

from pymongo import ASCENDING
from pymongo.collection import Collection


class MongoArtifactStore:
    def __init__(self, collection: Collection):
        self._c = collection

    def get_source_file(self, artifact_id: str) -> dict | None:
        doc = self._c.find_one({"_id": artifact_id, "kind": "source_file"})
        return doc

    def put_chunk_artifact(self, artifact: dict) -> None:
        self._c.insert_one({**artifact, "_id": artifact["artifact_id"]})

    def delete(self, artifact_id: str) -> None:
        # Idempotent by construction; safe to retry.
        self._c.delete_one({"_id": artifact_id})

    def find_source_artifacts_older_than(self, cutoff: datetime) -> list[str]:
        return [
            doc["_id"]
            for doc in self._c.find(
                {"kind": "source_file", "created_at": {"$lt": cutoff}},
                {"_id": 1},
            )
        ]
