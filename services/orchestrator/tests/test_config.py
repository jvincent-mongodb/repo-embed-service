import pytest
from pydantic import ValidationError

from repo_embed_orchestrator.config import DEFAULT_INCLUDE_EXTENSIONS, Config


def _cfg(**overrides):
    base = {
        "repository_url": "https://example.com/repo.git",
        "repository_id": "repo-1",
        "inventory": {"include_paths": ["src"], "branches": {"main": {}}},
        "atlas": {
            "uri": "env:ATLAS_URI",
            "database": "db",
            "chunk_collection": "chunks",
            "state_collection": "state",
        },
        "redis": {"url": "env:REDIS_URL"},
    }
    base.update(overrides)
    return base


def test_minimal_config_uses_spec_defaults():
    cfg = Config.model_validate(_cfg())
    assert cfg.retry.max_retries_per_job == 3
    assert cfg.chunking.max_tokens is None  # unset by default (spec 5)
    assert cfg.chunking.strategy == "logical-section"
    assert cfg.chunking.overlap_tokens == 0
    assert cfg.embedding.model == "voyage-4-nano"
    assert cfg.embedding.max_inflight_per_worker == 1
    assert cfg.concurrency == 1
    assert cfg.oversized_policy == "skip"
    assert cfg.include_extensions == list(DEFAULT_INCLUDE_EXTENSIONS)


def test_retry_cap_is_three():
    Config.model_validate(_cfg(retry={"max_retries_per_job": 3}))
    with pytest.raises(ValidationError):
        Config.model_validate(_cfg(retry={"max_retries_per_job": 4}))


def test_missing_required_fields_fail():
    with pytest.raises(ValidationError):
        Config.model_validate({k: v for k, v in _cfg().items() if k != "atlas"})
    with pytest.raises(ValidationError):
        Config.model_validate({k: v for k, v in _cfg().items() if k != "repository_url"})


def test_malformed_branch_fails():
    bad = _cfg()
    bad["inventory"] = {"include_paths": ["src"], "branches": {"bad..name": {}}}
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def test_empty_branches_fail():
    bad = _cfg()
    bad["inventory"] = {"include_paths": ["src"], "branches": {}}
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def test_malformed_path_fails():
    bad = _cfg()
    bad["inventory"] = {"include_paths": ["src/../etc"], "branches": {"main": {}}}
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def test_overlap_must_be_below_max_tokens():
    bad = _cfg(chunking={"max_tokens": 100, "overlap_tokens": 100})
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def test_bad_extension_fails():
    with pytest.raises(ValidationError):
        Config.model_validate(_cfg(include_extensions=["py"]))
