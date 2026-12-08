"""Real-runtime model test (spec §12: keep a smaller test that exercises the
actual local model runtime; fakes cover everything else).

Skipped when sentence-transformers is not installed. Run it in the service
image, where the `[model]` extra is present:

    docker run --rm -v hf-cache:/models --entrypoint sh repo-embed-embedding -c \
      "pip install -q -e '.[dev]' && python -m pytest tests/test_real_model.py"

Override the model with EMBEDDING_TEST_MODEL.
"""
from __future__ import annotations

import os

import pytest

pytest.importorskip("sentence_transformers")

from repo_embed_embedding.model import SentenceTransformerBackend

MODEL = os.environ.get("EMBEDDING_TEST_MODEL", "MongoDB/voyage-4-nano")


@pytest.fixture(scope="module")
def backend():
    backend = SentenceTransformerBackend(MODEL, device="cpu", prompt_name="document")
    backend.load()
    return backend


def test_real_model_loads_and_embeds(backend):
    vectors = backend.embed(["hello world", "another chunk"])

    assert len(vectors) == 2
    # Reported dimension must equal the actual vector length — the Atlas
    # vector index and every written record depend on it.
    assert all(len(vector) == backend.dimensions for vector in vectors)
    assert backend.dimensions > 0


def test_prompt_actually_changes_output(backend):
    prompted = backend.embed(["hello world"])[0]

    unprompted = SentenceTransformerBackend(MODEL, device="cpu")
    unprompted.load()
    plain = unprompted.embed(["hello world"])[0]

    assert any(abs(a - b) > 1e-6 for a, b in zip(prompted, plain))
