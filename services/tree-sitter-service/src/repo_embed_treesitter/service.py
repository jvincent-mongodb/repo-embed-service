"""FastAPI app for the Tree-sitter parsing service (spec §3.3, §7.1).

Versioned HTTP boundary:

- ``POST /v1/parse`` — parse one source file; the caller (the chunker
  worker) awaits the structured response. Per-file outcomes are always 200
  with a status of ``ok`` / ``unsupported`` / ``failed`` so the chunker can
  apply the documented deterministic fallback (spec §7.2); 500 is reserved
  for unexpected service faults.
- ``GET /v1/health`` — supported extensions, languages, and the parser
  version, so deployments can verify the registry at startup.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .parser import TreeSitterParser
from .runner import ParseRunner

log = logging.getLogger("repo_embed_treesitter.service")


class ParseRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str


class HealthResponse(BaseModel):
    status: str
    supported_extensions: list[str]
    languages: list[str]
    parser_version: str
    max_concurrent_parse: int


def create_app(runner: ParseRunner, parser: TreeSitterParser) -> FastAPI:
    app = FastAPI(title="repo-embed-treesitter", version="1")

    @app.post("/v1/parse")
    async def parse(request: ParseRequest) -> dict:
        outcome = await runner.parse(path=request.path, content=request.content)
        return outcome.to_dict()

    @app.get("/v1/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            supported_extensions=list(parser.registry.supported_extensions),
            languages=list(parser.registry.languages),
            parser_version=parser.parser_version,
            max_concurrent_parse=runner.max_concurrent,
        )

    return app
