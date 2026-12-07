"""Embedding worker cycle tests (spec §7.3, §8 + completion contract).

Cover: binding cycle ordering (no next pop before input deletion), awaited
embedding in bounded batches, idempotent Atlas write, terminal outcome
reporting (success after durable write, failure after retries), zero-chunk
files, and orphan reconciliation.
"""
from __future__ import annotations

import pytest

from repo_embed_embedder.embed_client import EmbedError
from repo_embed_embedder.reconciler import reconcile_chunk_artifacts
from repo_embed_embedder.worker import EmbedderWorker

from fakes import (
    FakeArtifactStore,
    FakeEmbedder,
    FakeQueue,
    FakeState,
    FakeWriter,
    make_chunk,
    make_chunk_artifact,
    make_config,
    make_event,
)


@pytest.fixture
def world():
    log: list = []
    queue = FakeQueue(log)
    store = FakeArtifactStore(log)
    embedder = FakeEmbedder(log)
    writer = FakeWriter(log)
    state = FakeState(log)

    def build(config=None) -> EmbedderWorker:
        return EmbedderWorker(
            config=config or make_config(),
            queue=queue,
            store=store,
            embedder=embedder,
            writer=writer,
            state=state,
        )

    return log, queue, store, embedder, writer, state, build


def test_binding_cycle_order_and_contract(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    queue.incoming = [make_event()]

    assert build().run_once(timeout=0) is True

    assert log == [
        ("pop", "new_chunk"),
        ("get", "art-1"),
        ("embed", 2),
        ("write", 2),
        ("report", "src/a.py", True),
        ("delete", "art-1"),
    ]
    # Records carry model identity and deterministic IDs (spec §8, §9.1).
    assert {doc["model"] for doc in writer.written} == {"voyage-4-nano"}
    assert len({doc["_id"] for doc in writer.written}) == 2
    assert state.outcomes == [{"path": "src/a.py", "ok": True, "error": None}]


def test_no_next_pop_until_input_deleted(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    store.chunks["art-2"] = make_chunk_artifact(_id="art-2", source_path="src/b.py")
    queue.incoming = [
        make_event(),
        make_event(event_id="evt-2", artifact_id="art-2", source_path="src/b.py"),
    ]
    worker = build()
    worker.run_once(timeout=0)
    worker.run_once(timeout=0)

    first_delete = log.index(("delete", "art-1"))
    second_pop = 1 + log[1:].index(("pop", "new_chunk"))
    assert first_delete < second_pop
    assert len(writer.written) == 4


def test_report_success_only_after_write_is_durable(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    write_idx = log.index(("write", 2))
    report_idx = log.index(("report", "src/a.py", True))
    assert write_idx < report_idx


def test_missing_artifact_fails_the_file(world):
    log, queue, store, embedder, writer, state, build = world
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert state.outcomes == [
        {"path": "src/a.py", "ok": False, "error": "chunk artifact missing"}
    ]
    assert writer.written == []


def test_zero_chunk_file_reports_success_without_embedding(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact(chunks=[])
    queue.incoming = [make_event(chunk_count=0)]

    build().run_once(timeout=0)

    # Nothing to embed or write, but the run still gets its terminal outcome
    # and the artifact is consumed.
    assert embedder.calls == []
    assert writer.written == []
    assert state.outcomes == [{"path": "src/a.py", "ok": True, "error": None}]
    assert store.deleted == ["art-1"]


def test_transient_embed_error_is_retried_in_place(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    embedder.responses = [EmbedError("timed out", transient=True)]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert [entry for entry in log if entry[0] == "embed"] == [("embed", 2), ("embed", 2)]
    assert len(writer.written) == 2
    assert state.outcomes[0]["ok"] is True


def test_permanent_embed_error_reports_and_cleans_up(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    embedder.responses = [EmbedError("HTTP 422: batch too large", transient=False)]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert state.outcomes[0]["ok"] is False
    assert "batch too large" in state.outcomes[0]["error"]
    assert writer.written == []
    assert ("delete", "art-1") in log  # run-level retry re-dispatches the file


def test_transient_write_error_is_retried_in_place(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    writer.failures = [ConnectionError("connection reset")]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert [entry for entry in log if entry[0] == "write"] == [("write", 2), ("write", 2)]
    assert len(writer.written) == 2
    assert state.outcomes[0]["ok"] is True


def test_permanent_write_error_reports_failure(world):
    log, queue, store, embedder, writer, state, build = world
    store.chunks["art-1"] = make_chunk_artifact()
    writer.failures = [ValueError("document too large")]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert state.outcomes[0]["ok"] is False
    assert "document too large" in state.outcomes[0]["error"]
    assert ("delete", "art-1") in log


def test_large_file_is_embedded_in_bounded_batches(world):
    log, queue, store, embedder, writer, state, build = world
    chunks = [make_chunk(i) for i in range(5)]
    store.chunks["art-1"] = make_chunk_artifact(chunks=chunks)
    queue.incoming = [make_event(chunk_count=5)]
    config = make_config(embedding={"batch_size": 2})

    build(config).run_once(timeout=0)

    # One in-flight request at a time, each within the batch bound (spec §8).
    assert [len(call) for call in embedder.calls] == [2, 2, 1]
    # All five chunks land in a single idempotent write.
    assert len(writer.written) == 5
    assert [doc["chunk_index"] for doc in writer.written] == [0, 1, 2, 3, 4]
    assert state.outcomes[0]["ok"] is True


def test_orphan_reconciliation_skips_referenced_artifacts(world):
    log, queue, store, embedder, writer, state, build = world
    store.old = ["orphan-1", "referenced-2", "orphan-3"]
    queue.referenced = {"referenced-2"}

    removed = reconcile_chunk_artifacts(
        store=store, queue=queue, queue_name="new_chunk", max_age_seconds=3600
    )

    assert removed == 2
    assert sorted(store.deleted) == ["orphan-1", "orphan-3"]
