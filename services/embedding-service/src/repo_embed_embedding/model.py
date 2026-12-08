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

import logging
from typing import Protocol

log = logging.getLogger("repo_embed_embedding.model")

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
        prompt_name: str | None = None,
    ):
        self._model_name = model
        self._device = None if device == "auto" else device
        self._cpu_threads = cpu_threads
        self._prompt_name = prompt_name
        self._model = None
        self._dimensions = 0

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def prompt_name(self) -> str | None:
        return self._prompt_name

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
            model_kwargs = {}
            effective_device = self._device
            if effective_device is None:
                effective_device = "cuda" if torch.cuda.is_available() else "cpu"
            if effective_device == "cpu":
                # Some models (e.g. voyage-4-nano) default to bfloat16, which
                # is significantly slower on CPU; float32 is the CPU baseline.
                model_kwargs["dtype"] = torch.float32
            self._model = SentenceTransformer(
                self._model_name, device=self._device, model_kwargs=model_kwargs or None
            )
        except Exception as exc:
            raise InferenceError(
                f"failed to load model {self._model_name}: {exc}"
            ) from exc
        # Self-calibrate the reported dimension from a real embedding: some
        # models report a dimension that disagrees with their actual output
        # (voyage-4-nano reports 2048 via the runtime but emits 1024-length
        # vectors). The stored/written dimension must be the real vector
        # length or the Atlas vector index and every record would be wrong.
        probe = self.embed(["dimension probe"])  # one vector in, one out
        probed = len(probe[0])
        reported = self._model.get_sentence_embedding_dimension()
        if reported and int(reported) != probed:
            log.warning(
                "dimension_mismatch",
                extra={"reported": int(reported), "actual": probed},
            )
        self._dimensions = probed

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            raise InferenceError("model is not loaded")
        try:
            vectors = self._model.encode(
                list(texts), convert_to_numpy=True, prompt_name=self._prompt_name
            )
        except Exception as exc:
            raise InferenceError(
                f"inference failed: {exc}", transient=_looks_transient(exc)
            ) from exc
        return [row.tolist() for row in vectors]
