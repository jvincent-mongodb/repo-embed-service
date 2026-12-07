"""Chunk artifact and event contracts (spec §7.3).

One chunk artifact per source file, carrying the file's full chunk list; one
``new_chunk`` event per source file. This keeps per-file completion tracking
unambiguous for the embedding worker (see the completion contract in
``services/orchestrator``). Artifacts are immutable and UUID-addressed; the
source content checksum is a separate field, never the identity.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class ChunkRecord:
    index: int
    content: str
    start_line: int
    end_line: int
    # Structural metadata (name/kind/hierarchy) when the chunk came from a
    # parsed section; None for gap/fallback text chunks.
    section: dict | None


@dataclass(frozen=True)
class ChunkArtifact:
    artifact_id: str
    run_id: str
    repository_id: str
    branch: str
    source_path: str
    source_file: str
    source_commit: str
    language: str | None
    grammar_version: str | None
    parser_version: str | None
    parser_status: str  # ok | unsupported | failed
    strategy: str  # logical-section | text-fallback
    chunks: tuple[ChunkRecord, ...]
    source_hash: str
    created_at: datetime

    @staticmethod
    def create(
        *,
        run_id: str,
        repository_id: str,
        branch: str,
        source_path: str,
        source_commit: str,
        language: str | None,
        grammar_version: str | None,
        parser_version: str | None,
        parser_status: str,
        strategy: str,
        chunks: list[ChunkRecord],
        source_hash: str,
    ) -> "ChunkArtifact":
        return ChunkArtifact(
            artifact_id=str(uuid.uuid4()),
            run_id=run_id,
            repository_id=repository_id,
            branch=branch,
            source_path=source_path,
            source_file=source_path.rsplit("/", 1)[-1],
            source_commit=source_commit,
            language=language,
            grammar_version=grammar_version,
            parser_version=parser_version,
            parser_status=parser_status,
            strategy=strategy,
            chunks=tuple(chunks),
            source_hash=source_hash,
            created_at=datetime.now(timezone.utc),
        )

    def to_dict(self) -> dict:
        data = asdict(self)
        data["kind"] = "chunk"
        return data


def new_chunk_event(
    *,
    artifact_id: str,
    run_id: str,
    repository_id: str,
    branch: str,
    source_path: str,
    source_commit: str,
    chunk_count: int,
) -> dict:
    """Small queue message: IDs and routing/trace metadata only (spec §7.3)."""
    return {
        "event_id": str(uuid.uuid4()),
        "artifact_id": artifact_id,
        "event_type": "new_chunk",
        "stage": "embed",
        "run_id": run_id,
        "repository_id": repository_id,
        "branch": branch,
        "source_path": source_path,
        "source_commit": source_commit,
        "chunk_count": chunk_count,
    }
