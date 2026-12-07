"""Chunk record construction tests (spec §6.3, §9.1).

Cover: deterministic IDs (stable across rebuilds, distinct per index/commit/
branch), the required §9.1 fields, content hashing, and vector/chunk count
validation before any write.
"""
from __future__ import annotations

import hashlib

import pytest

from repo_embed_embedder.models import build_chunk_records, chunk_record_id

from fakes import make_chunk, make_chunk_artifact

VECTORS = [[0.1, 0.2], [0.3, 0.4]]


def test_ids_are_deterministic_and_distinct():
    base = chunk_record_id("repo-1", "main", "src/a.py", "sha1", 0)

    assert base == chunk_record_id("repo-1", "main", "src/a.py", "sha1", 0)
    assert base != chunk_record_id("repo-1", "main", "src/a.py", "sha1", 1)
    assert base != chunk_record_id("repo-1", "main", "src/a.py", "sha2", 0)
    assert base != chunk_record_id("repo-1", "release/2.x", "src/a.py", "sha1", 0)
    assert base != chunk_record_id("repo-2", "main", "src/a.py", "sha1", 0)


def test_records_carry_all_required_fields():
    artifact = make_chunk_artifact()
    records = build_chunk_records(
        artifact, VECTORS, model="voyage-4-nano", dimensions=2
    )

    assert len(records) == 2
    first = records[0]
    assert first["_id"] == chunk_record_id("repo-1", "main", "src/a.py", "sha1", 0)
    assert first["repository_id"] == "repo-1"
    assert first["branch"] == "main"
    assert first["source_file"] == "a.py"
    assert first["source_path"] == "src/a.py"
    assert first["source_commit"] == "sha1"
    assert first["chunk_index"] == 0
    assert first["content"] == "chunk 0"
    assert first["embedding"] == [0.1, 0.2]
    assert first["model"] == "voyage-4-nano"
    assert first["dimensions"] == 2
    assert first["chunking"] == {
        "strategy": "logical-section",
        "language": "python",
        "grammar_version": "0.23",
        "parser_version": "1.0",
        "parser_status": "ok",
    }
    assert first["section"]["name"] == "fn_0"
    assert first["start_line"] == 1
    assert first["end_line"] == 9
    assert first["content_hash"] == hashlib.sha256(b"chunk 0").hexdigest()
    assert first["indexed_at"] is not None


def test_section_and_line_ranges_may_be_absent():
    artifact = make_chunk_artifact(chunks=[make_chunk(0, section=None)])
    record = build_chunk_records(
        artifact, [[0.1]], model="voyage-4-nano", dimensions=1
    )[0]

    assert record["section"] is None


def test_vector_count_mismatch_is_rejected():
    artifact = make_chunk_artifact()

    with pytest.raises(ValueError):
        build_chunk_records(artifact, [[0.1]], model="voyage-4-nano", dimensions=1)


def test_zero_chunks_produce_zero_records():
    artifact = make_chunk_artifact(chunks=[])

    assert build_chunk_records(artifact, [], model="m", dimensions=1) == []
