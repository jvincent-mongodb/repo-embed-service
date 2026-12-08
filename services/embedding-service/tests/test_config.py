"""Embedding service config tests (spec §5).

Cover: defaults (batch size unset, conservative internal cap; conservative
service concurrency), validation bounds, and ignoring sections owned by
other stages of the shared config file.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from repo_embed_embedding.config import (
    DEFAULT_MAX_BATCH,
    EmbeddingServiceConfig,
    load_config,
)


def test_defaults_match_spec():
    config = EmbeddingServiceConfig.model_validate({})

    assert config.embedding.model == "MongoDB/voyage-4-nano"
    assert config.embedding.batch_size is None  # unset by default (spec §5)
    assert config.max_batch == DEFAULT_MAX_BATCH  # bounded anyway (spec §8)
    assert config.embedding.max_concurrent_inference_per_instance == 1
    assert config.embedding.cpu_threads is None
    assert config.embedding.device == "auto"
    assert config.service.port == 8000


def test_configured_batch_size_overrides_internal_cap():
    config = EmbeddingServiceConfig.model_validate({"embedding": {"batch_size": 16}})

    assert config.max_batch == 16


@pytest.mark.parametrize(
    "section",
    [
        {"batch_size": 0},
        {"max_concurrent_inference_per_instance": 0},
        {"cpu_threads": 0},
    ],
)
def test_invalid_limits_rejected(section):
    with pytest.raises(ValidationError):
        EmbeddingServiceConfig.model_validate({"embedding": section})


def test_unrelated_sections_are_ignored():
    config = EmbeddingServiceConfig.model_validate(
        {
            "repository_url": "https://git.example/repo.git",
            "inventory": {"include_paths": ["src"], "branches": {"main": {}}},
            "redis": {"url": "redis://localhost:6379/0"},
            "atlas": {"uri": "env:ATLAS_URI", "database": "db"},
            "embedding": {
                "model": "voyage-4-nano",
                "worker_replicas": 4,  # worker-side; not this stage's concern
                "max_inflight_per_worker": 1,
            },
        }
    )

    assert config.embedding.model == "voyage-4-nano"


def test_load_config_reads_yaml(tmp_path):
    path = tmp_path / "indexing.yaml"
    path.write_text(
        "embedding:\n  batch_size: 4\n  device: cpu\nservice:\n  port: 9000\n"
    )

    config = load_config(path)

    assert config.max_batch == 4
    assert config.embedding.device == "cpu"
    assert config.service.port == 9000


def test_load_config_rejects_non_mapping(tmp_path):
    path = tmp_path / "indexing.yaml"
    path.write_text("- just\n- a\n- list\n")

    with pytest.raises(ValueError):
        load_config(path)
