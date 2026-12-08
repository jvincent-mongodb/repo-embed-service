"""Externalized configuration and inventory schema (spec §5).

Validation fails before any processing: missing required fields, malformed
branches or paths, and an out-of-range retry policy are all rejected here.
The effective configuration is logged at startup with secrets redacted.

Sections the orchestrator does not consume (``chunking``, ``embedding``,
``services``) are validated here so a single versioned config file serves the
whole deployment; the worker pools and FastAPI services own their behavior.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .paths import canonicalize

# Documented initial default (spec §5: "Use a documented initial default
# list"). Refine together with the Tree-sitter grammar registry (spec §14).
DEFAULT_INCLUDE_EXTENSIONS: tuple[str, ...] = (
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java",
    ".kt", ".kts", ".scala", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".sh", ".bash",
)

_BRANCH_ILLEGAL = re.compile(r"[\x00-\x20 ~^:?*\[\\]")


def _validate_branch_name(name: str) -> str:
    if (
        not name
        or _BRANCH_ILLEGAL.search(name)
        or ".." in name
        or "@{" in name
        or "//" in name
        or name.startswith(("-", "/"))
        or name.endswith(("/", ".", ".lock"))
    ):
        raise ValueError(f"malformed branch name: {name!r}")
    return name


class BranchInventory(BaseModel):
    """A branch entry; unset path settings inherit the shared inventory."""

    model_config = ConfigDict(extra="forbid")

    include_paths: list[str] | None = None
    exclude_paths: list[str] | None = None

    @field_validator("include_paths", "exclude_paths")
    @classmethod
    def _canon(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else [canonicalize(p) for p in value]


class Inventory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_paths: list[str]
    exclude_paths: list[str] = []
    branches: dict[str, BranchInventory]

    @field_validator("include_paths", "exclude_paths")
    @classmethod
    def _canon(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("inventory.include_paths must be non-empty")
        return [canonicalize(p) for p in value]

    @field_validator("branches")
    @classmethod
    def _branches(cls, value: dict[str, BranchInventory]) -> dict[str, BranchInventory]:
        if not value:
            raise ValueError("inventory.branches must name at least one branch")
        return {_validate_branch_name(name): entry for name, entry in value.items()}


class AtlasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uri: str  # secret or "env:VAR_NAME" reference — never logged raw
    database: str
    chunk_collection: str
    state_collection: str


class PipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The intermediate artifact store; the spec's configurable default is a
    # dedicated collection in the main Atlas deployment (§4).
    artifact_store: Literal["atlas-collection"] = "atlas-collection"
    artifact_collection: str = "artifacts"


class RedisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # secret or "env:VAR_NAME" reference
    new_file_queue: str = "new_file"
    new_chunk_queue: str = "new_chunk"


class RetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_retries_per_job: int = 3

    @field_validator("max_retries_per_job")
    @classmethod
    def _cap(cls, value: int) -> int:
        # Spec §5: defaults to 3 retries after the initial attempt; values
        # above 3 are not allowed.
        if not 0 <= value <= 3:
            raise ValueError("retry.max_retries_per_job must be between 0 and 3")
        return value


class CompletionConfig(BaseModel):
    """How long the orchestrator waits for workers to finish dispatched work
    before failing the run (cursor is not advanced on timeout)."""

    model_config = ConfigDict(extra="forbid")

    timeout_seconds: int = 3600
    poll_seconds: float = 5.0


class ChunkingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: str = "logical-section"
    max_tokens: int | None = None  # unset by default (spec §5)
    overlap_tokens: int = 0
    parser_options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _overlap_below_max(self) -> "ChunkingConfig":
        if self.overlap_tokens < 0:
            raise ValueError("chunking.overlap_tokens must be >= 0")
        if self.max_tokens is not None and self.overlap_tokens >= self.max_tokens:
            raise ValueError("chunking.overlap_tokens must be less than chunking.max_tokens")
        return self


class EmbeddingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = "MongoDB/voyage-4-nano"  # public Hugging Face model id
    # Applied by the embedding service when encoding chunks (asymmetric
    # retrieval models); the orchestrator never calls the service itself.
    prompt_name: str | None = None
    batch_size: int | None = None
    worker_replicas: int = 1
    max_inflight_per_worker: int = 1
    max_concurrent_inference_per_instance: int = 1
    cpu_threads: int | None = None
    device: str = "auto"  # auto | cpu | configured GPU device


class ServicesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tree_sitter_url: str | None = None
    embedding_url: str | None = None
    # Used by the chunker worker to route prose documents (.md/.rst/.txt/…)
    # to the text parser service; the orchestrator itself never calls it.
    text_parser_url: str | None = None


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_url: str
    repository_id: str
    inventory: Inventory
    include_extensions: list[str] = Field(default_factory=lambda: list(DEFAULT_INCLUDE_EXTENSIONS))
    max_file_bytes: int | None = None
    oversized_policy: Literal["skip", "error"] = "skip"
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    services: ServicesConfig = Field(default_factory=ServicesConfig)
    atlas: AtlasConfig
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    redis: RedisConfig
    concurrency: int = 1  # max simultaneous branch jobs (spec §5)
    lease_ttl_seconds: int = 7200
    retry: RetryConfig = Field(default_factory=RetryConfig)
    completion: CompletionConfig = Field(default_factory=CompletionConfig)

    @field_validator("repository_id")
    @classmethod
    def _repo_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("repository_id must be non-empty")
        return value

    @field_validator("include_extensions")
    @classmethod
    def _exts(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("include_extensions must be non-empty")
        for ext in value:
            if not ext.startswith(".") or len(ext) < 2:
                raise ValueError(f"malformed extension {ext!r}; expected e.g. '.py'")
        return [e.lower() for e in value]

    @field_validator("concurrency", "lease_ttl_seconds")
    @classmethod
    def _positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("value must be >= 1")
        return value


def load_config(path: str | Path) -> Config:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"config file {path} must contain a mapping at the top level")
    return Config.model_validate(raw)


def redacted_dump(config: Config) -> dict:
    """Effective configuration for startup logging, with secrets redacted.
    ``env:VAR`` references are safe to log (they name, not contain, secrets).
    A literal clone URL gets its userinfo stripped (spec §10: never log
    credential-bearing clone URLs)."""
    from .git import redact_url

    data = config.model_dump(mode="json")
    data["atlas"]["uri"] = (
        config.atlas.uri if config.atlas.uri.startswith("env:") else "***"
    )
    data["redis"]["url"] = (
        config.redis.url if config.redis.url.startswith("env:") else "***"
    )
    data["repository_url"] = (
        config.repository_url
        if config.repository_url.startswith("env:")
        else redact_url(config.repository_url)
    )
    return data
