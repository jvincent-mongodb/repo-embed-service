"""FastAPI app for the embedding service (spec §3.5, §8).

Versioned HTTP boundary, mirroring the parser service's ``/v1/parse``:

- ``POST /v1/embed`` — embed a bounded batch of texts; the caller awaits the
  vectors in the response. 422 for contract violations (empty/oversized
  batch), 503 for transient inference errors (client retries with backoff),
  500 for permanent ones.
- ``GET /v1/health`` — model identifier and embedding dimension, so chunk
  records and the Atlas vector index stay consistent and incompatible
  vectors are not mixed silently (spec §8, §9.3).
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from .model import InferenceError
from .runner import BatchTooLargeError, InferenceRunner

log = logging.getLogger("repo_embed_embedding.service")


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1)

    @field_validator("texts")
    @classmethod
    def _no_empty_texts(cls, value: list[str]) -> list[str]:
        # Zero-length inputs would mean zero-length embeddings (spec §7.2).
        if any(not text.strip() for text in value):
            raise ValueError("texts must not contain empty entries")
        return value


class EmbedResponse(BaseModel):
    vectors: list[list[float]]
    model: str
    dimensions: int


class HealthResponse(BaseModel):
    status: str
    model: str
    dimensions: int
    prompt_name: str | None
    max_batch: int
    max_concurrent_inference: int


def create_app(runner: InferenceRunner) -> FastAPI:
    app = FastAPI(title="repo-embed-embedding", version="1")

    @app.post("/v1/embed", response_model=EmbedResponse)
    async def embed(request: EmbedRequest) -> EmbedResponse:
        try:
            vectors = await runner.embed(request.texts)
        except BatchTooLargeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except InferenceError as exc:
            log.error(
                "embed_failed",
                extra={"transient": exc.transient, "error": str(exc)[:300]},
            )
            status = 503 if exc.transient else 500
            raise HTTPException(status_code=status, detail="embedding failed") from exc
        return EmbedResponse(
            vectors=vectors,
            model=runner.model_id,
            dimensions=runner.dimensions,
        )

    @app.get("/v1/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            model=runner.model_id,
            dimensions=runner.dimensions,
            prompt_name=getattr(runner, "prompt_name", None),
            max_batch=runner.max_batch,
            max_concurrent_inference=runner.max_concurrent,
        )

    return app
