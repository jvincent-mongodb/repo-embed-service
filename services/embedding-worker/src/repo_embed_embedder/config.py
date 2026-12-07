"""Embedding worker configuration.

Reads the same versioned config file as the orchestrator (spec §5) but
validates only what this stage needs; unrelated sections (inventory, branch
settings, chunking, tree-sitter tuning) are ignored here and owned elsewhere.
Secrets arrive as ``env:VAR_NAME`` references.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# When ``embedding.batch_size`` is unset (its documented default, spec §5) the
# worker still must not send a request larger than the service's per-request
# bound (spec §8); this mirrors the service's conservative internal cap.
DEFAULT_BATCH_SIZE = 32


class RedisSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str
    new_file_queue: str = "new_file"
    new_chunk_queue: str = "new_chunk"


class AtlasSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    uri: str
    database: str
    chunk_collection: str
    state_collection: str


class PipelineSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    artifact_collection: str = "artifacts"


class EmbeddingSection(BaseModel):
    """Worker-side embedding settings. ``max_inflight_per_worker`` defaults to
    1 (spec §5); this pool implements exactly that as the binding
    single-event cycle, so the setting is not read here."""

    model_config = ConfigDict(extra="ignore")

    batch_size: int | None = None  # unset by default (spec §5)

    @field_validator("batch_size")
    @classmethod
    def _batch_positive(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("embedding.batch_size must be >= 1 when set")
        return value


class ServicesSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    embedding_url: str | None = None


class WorkerSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    brpop_timeout_seconds: int = 5
    gc_interval_seconds: int = 1800
    gc_artifact_max_age_seconds: int = 86400


class RetrySection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_retries: int = 3

    @field_validator("max_retries")
    @classmethod
    def _cap(cls, value: int) -> int:
        if not 0 <= value <= 3:
            raise ValueError("retry.max_retries must be between 0 and 3")
        return value


class EmbedderConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    redis: RedisSection
    atlas: AtlasSection
    pipeline: PipelineSection = Field(default_factory=PipelineSection)
    embedding: EmbeddingSection = Field(default_factory=EmbeddingSection)
    services: ServicesSection = Field(default_factory=ServicesSection)
    worker: WorkerSection = Field(default_factory=WorkerSection)
    retry: RetrySection = Field(default_factory=RetrySection)

    @model_validator(mode="after")
    def _embedding_url_required(self) -> "EmbedderConfig":
        if not self.services.embedding_url:
            raise ValueError(
                "services.embedding_url is required for the embedding worker"
            )
        return self

    @property
    def embed_batch_size(self) -> int:
        """Maximum chunk texts per inference call (spec §5, §8)."""
        return self.embedding.batch_size or DEFAULT_BATCH_SIZE


def load_config(path: str | Path) -> EmbedderConfig:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"config file {path} must contain a mapping at the top level")
    return EmbedderConfig.model_validate(raw)
