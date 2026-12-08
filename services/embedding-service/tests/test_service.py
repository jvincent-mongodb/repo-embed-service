"""Embedding service HTTP boundary tests (spec §8, §9.3).

Cover: the versioned /v1/embed contract (awaited vectors, model and
dimension on every response), request validation, transient vs permanent
error status codes, and the health endpoint exposing model identity so
records and the Atlas vector index stay consistent.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from repo_embed_embedding.model import InferenceError
from repo_embed_embedding.service import create_app

from fakes import FakeBackend, make_runner


@pytest.fixture
def client():
    backend = FakeBackend(dimensions=4)
    runner = make_runner(backend, max_batch=3)
    client = TestClient(create_app(runner))
    client.backend = backend
    return client


def test_embed_returns_vectors_with_model_identity(client):
    response = client.post("/v1/embed", json={"texts": ["alpha", "beta"]})

    assert response.status_code == 200
    body = response.json()
    assert len(body["vectors"]) == 2
    assert all(len(vector) == 4 for vector in body["vectors"])
    assert body["model"] == "voyage-4-nano"
    assert body["dimensions"] == 4


def test_embed_rejects_empty_text_list(client):
    response = client.post("/v1/embed", json={"texts": []})

    assert response.status_code == 422


def test_embed_rejects_empty_text_entries(client):
    response = client.post("/v1/embed", json={"texts": ["ok", "  "]})

    assert response.status_code == 422
    assert client.backend.calls == []


def test_embed_rejects_batch_over_limit(client):
    response = client.post("/v1/embed", json={"texts": ["a", "b", "c", "d"]})

    assert response.status_code == 422
    assert "limit of 3" in response.json()["detail"]
    assert client.backend.calls == []


def test_transient_inference_error_maps_to_503(client):
    client.backend.failures = [InferenceError("timed out", transient=True)]

    response = client.post("/v1/embed", json={"texts": ["a"]})

    assert response.status_code == 503


def test_permanent_inference_error_maps_to_500(client):
    client.backend.failures = [InferenceError("corrupt weights")]

    response = client.post("/v1/embed", json={"texts": ["a"]})

    assert response.status_code == 500


def test_dimension_mismatch_maps_to_500(client):
    client.backend.emitted_dimensions = 7

    response = client.post("/v1/embed", json={"texts": ["a"]})

    assert response.status_code == 500


def test_health_exposes_model_identity_and_limits(client):
    response = client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "model": "voyage-4-nano",
        "dimensions": 4,
        "prompt_name": None,
        "max_batch": 3,
        "max_concurrent_inference": 1,
    }
