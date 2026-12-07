"""Text parser service configuration.

Reads the same versioned config file as the orchestrator (spec §5) but
validates only what this stage needs; unrelated sections are ignored here
and owned elsewhere. No secrets needed.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ParserSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_concurrent_per_instance: int = 1

    @field_validator("max_concurrent_per_instance")
    @classmethod
    def _concurrency_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("parser.max_concurrent_per_instance must be >= 1")
        return value


class ServiceSection(BaseModel):
    """Listen address for this instance; ``services.text_parser_url`` in the
    shared config is how the chunker reaches it."""

    model_config = ConfigDict(extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8000


class TextParserServiceConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    parser: ParserSection = Field(default_factory=ParserSection)
    service: ServiceSection = Field(default_factory=ServiceSection)


def load_config(path: str | Path) -> TextParserServiceConfig:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"config file {path} must contain a mapping at the top level")
    return TextParserServiceConfig.model_validate(raw)
