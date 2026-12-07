"""Inference runner tests (spec §8).

Cover: awaited results, per-request batch bound, vector count/dimension
validation before returning, the service-side concurrency ceiling, and
keeping CPU inference off the event loop.
"""
from __future__ import annotations

import asyncio

import pytest

from repo_embed_embedding.model import InferenceError
from repo_embed_embedding.runner import BatchTooLargeError

from fakes import FakeBackend, make_runner


def run(coro):
    return asyncio.run(coro)


def test_embed_awaits_and_returns_validated_vectors():
    backend = FakeBackend(dimensions=3)
    runner = make_runner(backend)

    vectors = run(runner.embed(["a", "bb", "ccc"]))

    assert backend.calls == [["a", "bb", "ccc"]]
    assert len(vectors) == 3
    assert all(len(vector) == 3 for vector in vectors)


def test_batch_over_limit_rejected_without_calling_backend():
    backend = FakeBackend()
    runner = make_runner(backend, max_batch=2)

    with pytest.raises(BatchTooLargeError):
        run(runner.embed(["a", "b", "c"]))

    assert backend.calls == []


def test_vector_count_mismatch_is_a_permanent_error():
    backend = FakeBackend()
    backend.truncate = True
    runner = make_runner(backend)

    with pytest.raises(InferenceError) as excinfo:
        run(runner.embed(["a", "b"]))

    assert excinfo.value.transient is False


def test_vector_dimension_mismatch_is_a_permanent_error():
    backend = FakeBackend(dimensions=4)
    backend.emitted_dimensions = 5
    runner = make_runner(backend)

    with pytest.raises(InferenceError) as excinfo:
        run(runner.embed(["a"]))

    assert excinfo.value.transient is False


def test_backend_failures_propagate_with_classification():
    backend = FakeBackend()
    backend.failures = [InferenceError("timed out", transient=True)]
    runner = make_runner(backend)

    with pytest.raises(InferenceError) as excinfo:
        run(runner.embed(["a"]))

    assert excinfo.value.transient is True


def test_concurrency_ceiling_bounds_parallel_executions():
    backend = FakeBackend(latency=0.05)
    runner = make_runner(backend, max_concurrent=2)

    async def exercise():
        await asyncio.gather(*(runner.embed([f"text-{i}"]) for i in range(6)))

    run(exercise())

    assert len(backend.calls) == 6
    assert backend.max_active <= 2


def test_inference_does_not_block_the_event_loop():
    backend = FakeBackend(latency=0.1)
    runner = make_runner(backend)

    async def exercise():
        ticks = 0

        async def ticker():
            nonlocal ticks
            for _ in range(20):
                await asyncio.sleep(0.01)
                ticks += 1

        await asyncio.gather(runner.embed(["a"]), ticker())
        return ticks

    # The ticker keeps running while the 100ms CPU inference is in flight.
    assert run(exercise()) > 5


def test_shutdown_releases_executor():
    runner = make_runner()
    run(runner.embed(["a"]))

    runner.shutdown()

    with pytest.raises(RuntimeError):
        run(runner.embed(["a"]))
