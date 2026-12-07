"""Tree-sitter service HTTP boundary tests (spec §3.3, §7.1).

Cover: the versioned /v1/parse contract (always 200 with a status for
per-file outcomes), request validation, and the health endpoint exposing
the registry.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("tree_sitter_python")

from fastapi.testclient import TestClient

from repo_embed_treesitter.parser import TreeSitterParser
from repo_embed_treesitter.runner import ParseRunner
from repo_embed_treesitter.service import create_app


@pytest.fixture
def client():
    parser = TreeSitterParser()
    runner = ParseRunner(parser, max_concurrent=1)
    return TestClient(create_app(runner, parser))


def test_parse_supported_file_returns_sections(client):
    response = client.post(
        "/v1/parse",
        json={"path": "src/a.py", "content": "def a():\n    pass\n"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["language"] == "python"
    assert body["grammar_version"]
    assert body["parser_version"]
    assert body["error"] is None
    (section,) = body["sections"]
    assert section["kind"] == "function"
    assert section["name"] == "a"
    assert (section["start_line"], section["end_line"]) == (1, 2)
    assert section["children"] == []


def test_parse_unsupported_extension_is_a_200_fallback_outcome(client):
    response = client.post("/v1/parse", json={"path": "notes.txt", "content": "hi"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unsupported"
    assert body["sections"] == []


def test_parse_requires_path_and_content(client):
    assert client.post("/v1/parse", json={"content": "x"}).status_code == 422
    assert client.post("/v1/parse", json={"path": "a.py"}).status_code == 422
    assert client.post("/v1/parse", json={"path": "", "content": "x"}).status_code == 422


def test_health_exposes_registry_and_limits(client):
    response = client.get("/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert ".py" in body["supported_extensions"]
    assert "python" in body["languages"]
    assert body["parser_version"]
    assert body["max_concurrent_parse"] == 1
