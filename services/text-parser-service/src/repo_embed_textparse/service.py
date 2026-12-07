"""FastAPI app for the text parsing service.

Same versioned boundary as the Tree-sitter service, so the chunker worker
uses one client for both:

- ``POST /v1/parse`` — parse one document; the caller awaits the structured
  response. Per-file outcomes are always 200 with a status of ``ok`` /
  ``unsupported`` / ``failed`` so the chunker can apply its documented
  fallback; 500 is reserved for unexpected service faults.
- ``GET /v1/health`` — supported extensions, formats, parser version, limits.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .parser import TextParser
from .registry import FORMATS
from .runner import ParseRunner

log = logging.getLogger("repo_embed_textparse.service")


class ParseRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str


class HealthResponse(BaseModel):
    status: str
    supported_extensions: list[str]
    formats: list[str]
    parser_version: str
    max_concurrent_parse: int


def create_app(runner: ParseRunner, parser: TextParser) -> FastAPI:
    app = FastAPI(title="repo-embed-textparse", version="1")

    @app.post("/v1/parse")
    async def parse(request: ParseRequest) -> dict:
        outcome = await runner.parse(path=request.path, content=request.content)
        return outcome.to_dict()

    @app.get("/v1/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            supported_extensions=list(parser.supported_extensions),
            formats=list(FORMATS),
            parser_version=parser.parser_version,
            max_concurrent_parse=runner.max_concurrent,
        )

    return app
