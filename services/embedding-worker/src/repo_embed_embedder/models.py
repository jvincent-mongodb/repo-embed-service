"""Chunk record construction (spec §6.3, §9.1).

Each chunk document gets a deterministic ``_id`` over
``repository_id | branch | source_path | source_commit | chunk_index`` so a
retried run (same target commit) upserts identical records instead of
duplicating them, while a new commit's records are distinct (the orchestrator
deletes the file's old chunks before dispatching replacement work). The model
identifier and embedding dimension are stored on every record so incompatible
vectors are never mixed silently (spec §8).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone


def chunk_record_id(
    repository_id: str,
    branch: str,
    source_path: str,
    source_commit: str,
    chunk_index: int,
) -> str:
    key = f"{repository_id}|{branch}|{source_path}|{source_commit}|{chunk_index}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def build_chunk_records(
    artifact: dict,
    vectors: list[list[float]],
    *,
    model: str,
    dimensions: int,
    now: datetime | None = None,
) -> list[dict]:
    """Build the Atlas chunk documents for one source file's chunk artifact.

    ``vectors`` must align 1:1 with the artifact's chunk list (the caller
    validates counts via the embedding client before writing)."""
    now = now or datetime.now(timezone.utc)
    chunks = artifact.get("chunks") or []
    if len(vectors) != len(chunks):
        raise ValueError(
            f"{len(vectors)} vectors for {len(chunks)} chunks "
            f"of {artifact.get('source_path')}"
        )
    chunking = {
        "strategy": artifact.get("strategy"),
        "language": artifact.get("language"),
        "grammar_version": artifact.get("grammar_version"),
        "parser_version": artifact.get("parser_version"),
        "parser_status": artifact.get("parser_status"),
    }
    records = []
    for chunk, vector in zip(chunks, vectors):
        content = chunk["content"]
        records.append(
            {
                "_id": chunk_record_id(
                    artifact["repository_id"],
                    artifact["branch"],
                    artifact["source_path"],
                    artifact["source_commit"],
                    chunk["index"],
                ),
                "repository_id": artifact["repository_id"],
                "branch": artifact["branch"],
                "source_file": artifact["source_file"],
                "source_path": artifact["source_path"],
                "source_commit": artifact["source_commit"],
                "chunk_index": chunk["index"],
                "content": content,
                "embedding": vector,
                "model": model,
                "dimensions": dimensions,
                "chunking": chunking,
                "section": chunk.get("section"),
                "start_line": chunk.get("start_line"),
                "end_line": chunk.get("end_line"),
                "content_hash": _content_hash(content),
                "indexed_at": now,
            }
        )
    return records
