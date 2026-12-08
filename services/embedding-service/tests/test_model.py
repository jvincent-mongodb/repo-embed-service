"""Backend tests (spec §8): prompt support for asymmetric retrieval models,
fail-before-load behavior. Uses a fake runtime; torch/sentence-transformers
are exercised separately in the containerized model test.
"""
from __future__ import annotations

import pytest

from repo_embed_embedding.config import EmbeddingServiceConfig
from repo_embed_embedding.model import InferenceError, SentenceTransformerBackend


class FakeRow(list):
    def tolist(self):
        return list(self)


class FakeSTModel:
    def __init__(self):
        self.encode_kwargs = None

    def encode(self, texts, **kwargs):
        self.encode_kwargs = kwargs
        return [FakeRow([0.1, 0.2, 0.3]) for _ in texts]


def make_backend(prompt_name=None):
    backend = SentenceTransformerBackend("some-model", prompt_name=prompt_name)
    backend._model = FakeSTModel()
    backend._dimensions = 3
    return backend


def test_prompt_name_is_passed_to_the_runtime():
    backend = make_backend(prompt_name="document")

    backend.embed(["chunk text"])

    assert backend._model.encode_kwargs["prompt_name"] == "document"


def test_no_prompt_by_default():
    backend = make_backend()

    backend.embed(["chunk text"])

    assert backend._model.encode_kwargs["prompt_name"] is None


def test_embed_before_load_fails():
    backend = SentenceTransformerBackend("some-model")

    with pytest.raises(InferenceError, match="not loaded"):
        backend.embed(["x"])


def test_prompt_name_config():
    assert EmbeddingServiceConfig.model_validate({}).embedding.prompt_name is None
    cfg = EmbeddingServiceConfig.model_validate(
        {"embedding": {"prompt_name": "document"}}
    )
    assert cfg.embedding.prompt_name == "document"
