"""In-memory fakes for chunker worker tests."""
from __future__ import annotations

from repo_embed_chunker.parser_client import ParseOutcome


def make_event(**overrides) -> dict:
    event = {
        "event_id": "evt-1",
        "artifact_id": "art-1",
        "event_type": "new_file",
        "stage": "chunk",
        "run_id": "run-1",
        "repository_id": "repo-1",
        "branch": "main",
        "source_path": "src/a.py",
        "source_commit": "sha1",
    }
    event.update(overrides)
    return event


def make_source(content: bytes, **overrides) -> dict:
    doc = {
        "_id": "art-1",
        "kind": "source_file",
        "source_path": "src/a.py",
        "content": content,
        "content_hash": "abc123",
    }
    doc.update(overrides)
    return doc


class FakeQueue:
    def __init__(self, log: list):
        self.log = log
        self.incoming: list[dict] = []
        self.published: list[tuple[str, dict]] = []
        self.referenced: set[str] = set()

    def pop_blocking(self, queue: str, *, timeout: int) -> dict | None:
        self.log.append(("pop", queue))
        return self.incoming.pop(0) if self.incoming else None

    def publish(self, queue: str, message: dict) -> None:
        self.log.append(("publish", queue, message.get("source_path")))
        self.published.append((queue, message))

    def referenced_artifact_ids(self, queue: str) -> set[str]:
        return set(self.referenced)


class FakeArtifactStore:
    def __init__(self, log: list):
        self.log = log
        self.sources: dict[str, dict] = {}
        self.chunks: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.old: list[str] = []  # returned by find_source_artifacts_older_than

    def get_source_file(self, artifact_id: str) -> dict | None:
        self.log.append(("get", artifact_id))
        return self.sources.get(artifact_id)

    def put_chunk_artifact(self, artifact: dict) -> None:
        self.log.append(("put_chunk", artifact["source_path"]))
        self.chunks[artifact["artifact_id"]] = artifact

    def delete(self, artifact_id: str) -> None:
        self.log.append(("delete", artifact_id))
        self.deleted.append(artifact_id)
        self.sources.pop(artifact_id, None)

    def find_source_artifacts_older_than(self, cutoff) -> list[str]:
        return list(self.old)


class FakeParser:
    def __init__(self, log: list):
        self.log = log
        self.responses: list = []  # ParseOutcome or Exception, consumed in order
        self.default = ParseOutcome(status="unsupported")

    def parse(self, *, path: str, content: str) -> ParseOutcome:
        self.log.append(("parse", path))
        response = self.responses.pop(0) if self.responses else self.default
        if isinstance(response, Exception):
            raise response
        return response


class FakeState:
    def __init__(self):
        self.outcomes: list[dict] = []

    def record_file_outcome(self, repository_id, branch, run_id, source_path, *, ok, error=None):
        self.outcomes.append({"path": source_path, "ok": ok, "error": error})


def make_config(**overrides):
    from repo_embed_chunker.config import ChunkerConfig

    base = {
        "redis": {"url": "redis://localhost:6379/0"},
        "atlas": {
            "uri": "env:ATLAS_URI",
            "database": "db",
            "state_collection": "state",
        },
        "services": {"tree_sitter_url": "http://tree-sitter:8000"},
    }
    base.update(overrides)
    return ChunkerConfig.model_validate(base)
