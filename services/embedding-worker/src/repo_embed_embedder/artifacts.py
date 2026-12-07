"""MongoDB-backed intermediate artifact store access for the embedding
worker (spec §3.6, §7.3): fetch chunk artifacts by UUID, delete consumed
inputs, and find orphans for reconciliation.
"""
from __future__ import annotations

from datetime import datetime

from pymongo.collection import Collection


class MongoArtifactStore:
    def __init__(self, collection: Collection):
        self._c = collection

    def get_chunk_artifact(self, artifact_id: str) -> dict | None:
        return self._c.find_one({"_id": artifact_id, "kind": "chunk"})

    def delete(self, artifact_id: str) -> None:
        # Idempotent by construction; safe to retry.
        self._c.delete_one({"_id": artifact_id})

    def find_chunk_artifacts_older_than(self, cutoff: datetime) -> list[str]:
        return [
            doc["_id"]
            for doc in self._c.find(
                {"kind": "chunk", "created_at": {"$lt": cutoff}},
                {"_id": 1},
            )
        ]
