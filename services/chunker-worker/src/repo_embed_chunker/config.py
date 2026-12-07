"""Chunker worker configuration.

Reads the same versioned config file as the orchestrator (spec §5) but
validates only what this stage needs; unrelated sections (inventory, branch
settings, embedding service tuning) are ignored here and owned elsewhere.
Secrets arrive as ``env:VAR_NAME`` references.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RedisSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str
    new_file_queue: str = "new_file"
    new_chunk_queue: str = "new_chunk"


class AtlasSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    uri: str
    database: str
    state_collection: str


class PipelineSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    artifact_collection: str = "artifacts"


class ChunkingSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    strategy: str = "logical-section"
    max_tokens: int | None = None  # unset by default (spec §5)
    overlap_tokens: int = 0
    parser_options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _overlap_below_max(self) -> "ChunkingSection":
        if self.overlap_tokens < 0:
            raise ValueError("chunking.overlap_tokens must be >= 0")
        if self.max_tokens is not None and self.overlap_tokens >= self.max_tokens:
            raise ValueError("chunking.overlap_tokens must be less than chunking.max_tokens")
        return self


class ServicesSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tree_sitter_url: str | None = None
    # Optional: when set, prose documents (.md/.mdx/.rst/.txt, see
    # routing.DEFAULT_PROSE_EXTENSIONS) are parsed by the text parser
    # service instead of Tree-sitter.
    text_parser_url: str | None = None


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


class ChunkerConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    redis: RedisSection
    atlas: AtlasSection
    pipeline: PipelineSection = Field(default_factory=PipelineSection)
    chunking: ChunkingSection = Field(default_factory=ChunkingSection)
    services: ServicesSection = Field(default_factory=ServicesSection)
    worker: WorkerSection = Field(default_factory=WorkerSection)
    retry: RetrySection = Field(default_factory=RetrySection)

    @model_validator(mode="after")
    def _parser_url_required(self) -> "ChunkerConfig":
        if not self.services.tree_sitter_url:
            raise ValueError(
                "services.tree_sitter_url is required for the chunker worker"
            )
        return self


def load_config(path: str | Path) -> ChunkerConfig:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"config file {path} must contain a mapping at the top level")
    return ChunkerConfig.model_validate(raw)
