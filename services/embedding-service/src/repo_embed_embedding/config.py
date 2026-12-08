"""Embedding service configuration.

Reads the same versioned config file as the orchestrator (spec §5) but
validates only what this stage needs; unrelated sections (inventory, redis,
atlas, worker-side embedding settings such as ``worker_replicas`` and
``max_inflight_per_worker``) are ignored here and owned elsewhere. Secrets
arrive as ``env:VAR_NAME`` references; this stage needs none.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ``embedding.batch_size`` is unset by default (spec §5), but the service must
# still bound batch size as well as request count (spec §8) — this conservative
# internal cap applies until a configured value replaces it.
DEFAULT_MAX_BATCH = 32


class EmbeddingSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str = "MongoDB/voyage-4-nano"  # public Hugging Face model id
    # Asymmetric retrieval models (e.g. voyage-4-nano) define query/document
    # prompts but apply none by default; "document" prefixes indexed chunks.
    # Consumers should embed queries with the model's "query" prompt.
    prompt_name: str | None = None
    batch_size: int | None = None  # unset by default (spec §5)
    max_concurrent_inference_per_instance: int = 1
    cpu_threads: int | None = None
    device: str = "auto"  # auto | cpu | configured GPU device

    @field_validator("batch_size")
    @classmethod
    def _batch_positive(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("embedding.batch_size must be >= 1 when set")
        return value

    @field_validator("max_concurrent_inference_per_instance")
    @classmethod
    def _concurrency_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError(
                "embedding.max_concurrent_inference_per_instance must be >= 1"
            )
        return value

    @field_validator("cpu_threads")
    @classmethod
    def _threads_positive(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("embedding.cpu_threads must be >= 1 when set")
        return value


class ServiceSection(BaseModel):
    """Listen address for this instance; ``services.embedding_url`` in the
    shared config is how other stages reach it."""

    model_config = ConfigDict(extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8000


class EmbeddingServiceConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    embedding: EmbeddingSection = Field(default_factory=EmbeddingSection)
    service: ServiceSection = Field(default_factory=ServiceSection)

    @property
    def max_batch(self) -> int:
        """Effective per-request batch bound (spec §8)."""
        return self.embedding.batch_size or DEFAULT_MAX_BATCH


def load_config(path: str | Path) -> EmbeddingServiceConfig:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"config file {path} must contain a mapping at the top level")
    return EmbeddingServiceConfig.model_validate(raw)
