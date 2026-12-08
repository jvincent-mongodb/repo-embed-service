"""Text parser service tests: dispatch, HTTP boundary, and the chunker
contract round-trip."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from repo_embed_chunker.parser_client import ParseOutcome  # cross-service contract
from repo_embed_textparse.parser import TextParser
from repo_embed_textparse.runner import ParseRunner
from repo_embed_textparse.service import create_app

MD = "# Guide\n\nIntro words here.\n\n## Install\n\nDo the thing.\n"


@pytest.fixture
def client():
    parser = TextParser()
    return TestClient(create_app(ParseRunner(parser, max_concurrent=1), parser))


def test_dispatch_by_extension(client):
    for path, language in [
        ("docs/guide.md", "markdown"),
        ("docs/guide.markdown", "markdown"),
        ("docs/page.mdx", "markdown"),
        ("docs/guide.rst", "rst"),
        ("docs/notes.txt", "text"),
        ("docs/GUIDE.MD", "markdown"),
    ]:
        body = client.post("/v1/parse", json={"path": path, "content": MD}).json()
        assert body["status"] == "ok", path
        assert body["language"] == language, path


def test_unsupported_extension_is_a_200_fallback_outcome(client):
    body = client.post("/v1/parse", json={"path": "src/a.py", "content": "x"}).json()
    assert body["status"] == "unsupported"
    assert body["sections"] == []


def test_response_matches_chunker_contract(client):
    body = client.post(
        "/v1/parse", json={"path": "docs/guide.md", "content": MD}
    ).json()
    outcome = ParseOutcome.from_dict(body)  # the chunker's own deserializer

    assert outcome.status == "ok"
    assert outcome.language == "markdown"
    assert outcome.parser_version
    guide = outcome.sections[0]
    assert (guide.kind, guide.name) == ("heading", "Guide")
    assert [c.name for c in guide.children if c.kind == "heading"] == ["Install"]


def test_parse_requires_path_and_content(client):
    assert client.post("/v1/parse", json={"content": "x"}).status_code == 422
    assert client.post("/v1/parse", json={"path": "a.md"}).status_code == 422


def test_health(client):
    body = client.get("/v1/health").json()
    assert body["status"] == "ok"
    assert set(body["supported_extensions"]) == {
        ".md", ".markdown", ".mdx", ".rst", ".txt",
    }
    assert body["formats"] == ["markdown", "rst", "text"]
    assert body["max_concurrent_parse"] == 1


def test_txt_with_rst_structure_is_parsed_as_rst():
    # Snooty convention (MongoDB docs): reStructuredText lives in .txt files.
    from repo_embed_textparse.parser import TextParser

    outcome = TextParser().parse(
        path="content/agentengine/source/index.txt",
        content="Agent Engine\n============\n\nIntro.\n\nGet Started\n-----------\n\nDo it.\n",
    )
    assert outcome.status == "ok"
    assert outcome.language == "text"
    names = [s.name for s in outcome.sections]
    assert names == ["Agent Engine"]


def test_plain_txt_falls_back_to_paragraphs():
    from repo_embed_textparse.parser import TextParser

    outcome = TextParser().parse(
        path="notes.txt", content="just some prose.\n\nanother paragraph.\n"
    )
    assert outcome.status == "ok"
    assert outcome.sections[0].kind == "document"
    assert len(outcome.sections[0].children) == 2
