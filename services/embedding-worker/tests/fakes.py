"""In-memory fakes for embedding worker tests."""
from __future__ import annotations

from datetime import datetime, timezone

from repo_embed_embedder.embed_client import EmbedResult


def make_event(**overrides) -> dict:
    event = {
        "event_id": "evt-1",
        "artifact_id": "art-1",
        "event_type": "new_chunk",
        "stage": "embed",
        "run_id": "run-1",
        "repository_id": "repo-1",
        "branch": "main",
        "source_path": "src/a.py",
        "source_commit": "sha1",
        "chunk_count": 2,
    }
    event.update(overrides)
    return event


def make_chunk(index: int, **overrides) -> dict:
    chunk = {
        "index": index,
        "content": f"chunk {index}",
        "start_line": index * 10 + 1,
        "end_line": index * 10 + 9,
        "section": {"kind": "function", "name": f"fn_{index}", "parents": []},
    }
    chunk.update(overrides)
    return chunk


def make_chunk_artifact(chunks=None, **overrides) -> dict:
    if chunks is None:
        chunks = [make_chunk(0), make_chunk(1)]
    doc = {
        "_id": "art-1",
        "artifact_id": "art-1",
        "kind": "chunk",
        "run_id": "run-1",
        "repository_id": "repo-1",
        "branch": "main",
        "source_path": "src/a.py",
        "source_file": "a.py",
        "source_commit": "sha1",
        "language": "python",
        "grammar_version": "0.23",
        "parser_version": "1.0",
        "parser_status": "ok",
        "strategy": "logical-section",
        "chunks": chunks,
        "source_hash": "abc123",
        "created_at": datetime.now(timezone.utc),
    }
    doc.update(overrides)
    return doc


class FakeQueue:
    def __init__(self, log: list):
        self.log = log
        self.incoming: list[dict] = []
        self.referenced: set[str] = set()

    def pop_blocking(self, queue: str, *, timeout: int) -> dict | None:
        self.log.append(("pop", queue))
        return self.incoming.pop(0) if self.incoming else None

    def referenced_artifact_ids(self, queue: str) -> set[str]:
        return set(self.referenced)


class FakeArtifactStore:
    def __init__(self, log: list):
        self.log = log
        self.chunks: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.old: list[str] = []  # returned by find_chunk_artifacts_older_than

    def get_chunk_artifact(self, artifact_id: str) -> dict | None:
        self.log.append(("get", artifact_id))
        return self.chunks.get(artifact_id)

    def delete(self, artifact_id: str) -> None:
        self.log.append(("delete", artifact_id))
        self.deleted.append(artifact_id)
        self.chunks.pop(artifact_id, None)

    def find_chunk_artifacts_older_than(self, cutoff) -> list[str]:
        return list(self.old)


class FakeEmbedder:
    """Returns deterministic vectors; responses may be Exceptions."""

    def __init__(self, log: list, *, dimensions: int = 2):
        self.log = log
        self.dimensions = dimensions
        self.responses: list = []  # EmbedResult or Exception, consumed in order
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> EmbedResult:
        self.log.append(("embed", len(texts)))
        self.calls.append(list(texts))
        if self.responses:
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return EmbedResult(
            vectors=[[float(i)] * self.dimensions for i, _ in enumerate(texts)],
            model="voyage-4-nano",
            dimensions=self.dimensions,
        )


class FakeWriter:
    def __init__(self, log: list):
        self.log = log
        self.written: list[dict] = []
        self.failures: list[Exception] = []

    def write_chunks(self, docs: list[dict]) -> int:
        self.log.append(("write", len(docs)))
        if self.failures:
            raise self.failures.pop(0)
        self.written.extend(docs)
        return len(docs)


class FakeState:
    def __init__(self, log: list):
        self.log = log
        self.outcomes: list[dict] = []

    def record_file_outcome(self, repository_id, branch, run_id, source_path, *, ok, error=None):
        self.log.append(("report", source_path, ok))
        self.outcomes.append({"path": source_path, "ok": ok, "error": error})


def make_config(**overrides):
    from repo_embed_embedder.config import EmbedderConfig

    base = {
        "redis": {"url": "redis://localhost:6379/0"},
        "atlas": {
            "uri": "env:ATLAS_URI",
            "database": "db",
            "chunk_collection": "chunks",
            "state_collection": "state",
        },
        "services": {"embedding_url": "http://embedding:8000"},
    }
    base.update(overrides)
    return EmbedderConfig.model_validate(base)
