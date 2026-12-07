"""Client for the internal embedding FastAPI service (spec §3.5, §8).

Versioned HTTP boundary: ``POST {base_url}/v1/embed`` with a bounded batch of
chunk texts; the caller awaits the vectors in the response — no fire-and-
forget. Vector count is validated against the request before returning so a
malformed response can never reach Atlas.

Response contract::

    {
      "vectors": [[float, ...], ...],
      "model": str,
      "dimensions": int
    }

503 (and other 5xx) responses are transient — retry with bounded backoff;
4xx responses are permanent contract violations.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import httpx


class EmbedError(Exception):
    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    model: str
    dimensions: int = field(default=0)

    @staticmethod
    def from_dict(data: dict, *, expected: int) -> "EmbedResult":
        vectors = data.get("vectors")
        if not isinstance(vectors, list) or len(vectors) != expected:
            got = len(vectors) if isinstance(vectors, list) else "no"
            raise EmbedError(
                f"embedding service returned {got} vectors for {expected} texts"
            )
        return EmbedResult(
            vectors=vectors,
            model=data.get("model", ""),
            dimensions=int(data.get("dimensions") or 0),
        )


class EmbeddingClient:
    def __init__(self, base_url: str, *, timeout: float = 120.0, client=None):
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)

    def embed(self, texts: list[str]) -> EmbedResult:
        try:
            response = self._client.post(
                f"{self._base_url}/v1/embed",
                json={"texts": list(texts)},
            )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise EmbedError(f"embedding service unreachable: {exc}", transient=True) from exc
        if response.status_code >= 500:
            raise EmbedError(
                f"embedding service HTTP {response.status_code}", transient=True
            )
        if response.status_code != 200:
            raise EmbedError(
                f"embedding service HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        return EmbedResult.from_dict(response.json(), expected=len(texts))
