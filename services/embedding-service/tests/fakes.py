"""In-memory fakes for embedding service tests."""
from __future__ import annotations

import threading
import time


class FakeBackend:
    """Deterministic stand-in for the local model runtime.

    Tracks concurrent ``embed`` executions so tests can assert the
    service-side concurrency ceiling, and can be primed with failures or
    made to lie about vector shape so validation paths are exercised.
    """

    def __init__(self, *, model_id: str = "voyage-4-nano", dimensions: int = 4,
                 latency: float = 0.0):
        self.model_id = model_id
        self.dimensions = dimensions
        self.latency = latency
        self.calls: list[list[str]] = []
        self.failures: list[Exception] = []
        self.loaded = False
        self.active = 0
        self.max_active = 0
        # What embed actually emits per vector; tests set this != dimensions
        # to exercise dimension validation.
        self.emitted_dimensions = dimensions
        self.truncate = False  # emit one fewer vector than requested
        self._lock = threading.Lock()

    def load(self) -> None:
        self.loaded = True

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.failures:
            raise self.failures.pop(0)
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append(list(texts))
            if self.latency:
                time.sleep(self.latency)
            vectors = [
                [float(index)] * self.emitted_dimensions for index, _ in enumerate(texts)
            ]
            return vectors[:-1] if self.truncate else vectors
        finally:
            with self._lock:
                self.active -= 1


def make_runner(backend=None, **overrides):
    from repo_embed_embedding.runner import InferenceRunner

    backend = backend or FakeBackend()
    backend.load()
    options = {"max_concurrent": 1, "max_batch": 8}
    options.update(overrides)
    return InferenceRunner(backend, **options)
