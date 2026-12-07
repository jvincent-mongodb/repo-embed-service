"""Embedding model backends (spec §8).

The model is loaded once per service process, never per request or per queue
worker. The backend interface keeps the inference runtime replaceable behind
a stable ``embed(texts) -> vectors`` contract; the default adapter runs
Voyage-4-nano locally through sentence-transformers. Initialization failures
are raised eagerly (fail fast, spec §5/§8); inference failures are classified
transient/permanent so the HTTP layer can answer 503 vs 500 and clients can
apply bounded retry to transient errors only.
"""
from __future__ import annotations

from typing import Protocol

_MESSAGE_HINTS = (
    "timed out",
    "timeout",
    "connection reset",
    "temporarily unavailable",
    "try again",
    "out of memory",
)


def _looks_transient(exc: BaseException) -> bool:
    message = str(exc).lower()
    return any(hint in message for hint in _MESSAGE_HINTS)


class InferenceError(Exception):
    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


class EmbeddingBackend(Protocol):
    """Stable embedding interface (spec §8). Loaded once; ``embed`` is called
    off the event loop inside a bounded executor (see runner.py)."""

    model_id: str
    dimensions: int

    def load(self) -> None: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerBackend:
    """Local Voyage-4-nano inference via the sentence-transformers runtime.

    CPU is the supported baseline; ``device="auto"`` leaves device selection
    to the runtime (GPU when available), and ``cpu_threads`` caps native
    threads to fit the instance allocation (spec §4, §8).
    """

    def __init__(
        self,
        model: str,
        *,
        device: str = "auto",
        cpu_threads: int | None = None,
    ):
        self._model_name = model
        self._device = None if device == "auto" else device
        self._cpu_threads = cpu_threads
        self._model = None
        self._dimensions = 0

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def load(self) -> None:
        try:
            import torch
        except ImportError as exc:
            raise InferenceError(
                "torch is required by the sentence-transformers runtime"
            ) from exc
        if self._cpu_threads:
            torch.set_num_threads(self._cpu_threads)
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise InferenceError(
                "sentence-transformers runtime is not installed "
                "(pip install 'repo-embed-embedding[model]')"
            ) from exc
        try:
            self._model = SentenceTransformer(self._model_name, device=self._device)
        except Exception as exc:
            raise InferenceError(
                f"failed to load model {self._model_name}: {exc}"
            ) from exc
        dimensions = self._model.get_sentence_embedding_dimension()
        if not dimensions:
            raise InferenceError(
                f"model {self._model_name} reports no embedding dimension"
            )
        self._dimensions = int(dimensions)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            raise InferenceError("model is not loaded")
        try:
            vectors = self._model.encode(list(texts), convert_to_numpy=True)
        except Exception as exc:
            raise InferenceError(
                f"inference failed: {exc}", transient=_looks_transient(exc)
            ) from exc
        return [row.tolist() for row in vectors]
