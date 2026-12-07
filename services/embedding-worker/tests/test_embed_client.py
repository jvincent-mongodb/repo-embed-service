"""Embedding client tests (spec §8).

Cover: response parsing with model identity, vector-count validation before
returning, and transient/permanent classification of HTTP outcomes.
"""
from __future__ import annotations

import httpx
import pytest

from repo_embed_embedder.embed_client import EmbedError, EmbeddingClient


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, outcome):
        self.outcome = outcome  # FakeResponse or Exception
        self.requests: list[dict] = []

    def post(self, url, *, json):
        self.requests.append({"url": url, "json": json})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def make_client(outcome) -> tuple[EmbeddingClient, FakeHTTP]:
    http = FakeHTTP(outcome)
    return EmbeddingClient("http://embedding:8000/", client=http), http


def test_success_returns_vectors_and_model_identity():
    client, http = make_client(
        FakeResponse(
            200,
            {"vectors": [[0.1, 0.2]], "model": "voyage-4-nano", "dimensions": 2},
        )
    )

    result = client.embed(["a"])

    assert result.vectors == [[0.1, 0.2]]
    assert result.model == "voyage-4-nano"
    assert result.dimensions == 2
    assert http.requests[0]["url"] == "http://embedding:8000/v1/embed"
    assert http.requests[0]["json"] == {"texts": ["a"]}


def test_vector_count_mismatch_is_permanent():
    client, _ = make_client(
        FakeResponse(200, {"vectors": [[0.1]], "model": "m", "dimensions": 1})
    )

    with pytest.raises(EmbedError) as excinfo:
        client.embed(["a", "b"])

    assert excinfo.value.transient is False


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors_are_transient(status):
    client, _ = make_client(FakeResponse(status, text="boom"))

    with pytest.raises(EmbedError) as excinfo:
        client.embed(["a"])

    assert excinfo.value.transient is True


def test_client_errors_are_permanent():
    client, _ = make_client(FakeResponse(422, text="batch too large"))

    with pytest.raises(EmbedError) as excinfo:
        client.embed(["a"])

    assert excinfo.value.transient is False
    assert "batch too large" in str(excinfo.value)


def test_unreachable_service_is_transient():
    client, _ = make_client(httpx.ConnectError("refused"))

    with pytest.raises(EmbedError) as excinfo:
        client.embed(["a"])

    assert excinfo.value.transient is True
