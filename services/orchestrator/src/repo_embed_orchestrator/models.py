"""Artifact and event contracts (spec §7.3).

Artifacts are immutable per stage and addressed by a UUID ``artifact_id``;
the content checksum is a separate field so identity and integrity/dedup are
not conflated. Queue events are small: they reference the artifact by ID and
carry only routing and trace metadata, never the payload.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class SourceFileArtifact:
    artifact_id: str
    run_id: str
    repository_id: str
    branch: str
    source_path: str
    source_file: str
    source_commit: str
    content: bytes
    content_hash: str
    created_at: datetime

    @staticmethod
    def create(
        *,
        run_id: str,
        repository_id: str,
        branch: str,
        source_path: str,
        source_commit: str,
        content: bytes,
    ) -> "SourceFileArtifact":
        return SourceFileArtifact(
            artifact_id=str(uuid.uuid4()),
            run_id=run_id,
            repository_id=repository_id,
            branch=branch,
            source_path=source_path,
            source_file=source_path.rsplit("/", 1)[-1],
            source_commit=source_commit,
            content=content,
            content_hash=hashlib.sha256(content).hexdigest(),
            created_at=_utcnow(),
        )


@dataclass(frozen=True)
class NewFileEvent:
    event_id: str
    artifact_id: str
    run_id: str
    repository_id: str
    branch: str
    source_path: str
    source_commit: str
    event_type: str = "new_file"
    stage: str = "chunk"

    @staticmethod
    def create(
        *,
        artifact_id: str,
        run_id: str,
        repository_id: str,
        branch: str,
        source_path: str,
        source_commit: str,
    ) -> "NewFileEvent":
        return NewFileEvent(
            event_id=str(uuid.uuid4()),
            artifact_id=artifact_id,
            run_id=run_id,
            repository_id=repository_id,
            branch=branch,
            source_path=source_path,
            source_commit=source_commit,
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RunCounts:
    """Per-branch outcome counters (spec §9.2)."""

    discovered: int = 0
    included: int = 0
    skipped: int = 0
    added: int = 0
    updated: int = 0
    deleted: int = 0
    failed: int = 0

    def to_dict(self) -> dict:
        return asdict(self)
