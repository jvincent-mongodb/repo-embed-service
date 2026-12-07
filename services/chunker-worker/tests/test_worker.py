"""Chunker worker cycle tests (spec §7.3 + completion contract).

Cover: binding cycle ordering (no next pop before input deletion), artifact
retrieval, parse await, chunk artifact storage, exactly one new_chunk event
per file, input deletion, permanent/transient failure handling, zero-chunk
files, and orphan reconciliation.
"""
from __future__ import annotations

import pytest

from repo_embed_chunker.chunker import Section
from repo_embed_chunker.parser_client import ParseOutcome, ParserError
from repo_embed_chunker.reconciler import reconcile_source_artifacts
from repo_embed_chunker.worker import ChunkerWorker

from fakes import (
    FakeArtifactStore,
    FakeParser,
    FakeQueue,
    FakeState,
    make_config,
    make_event,
    make_source,
)

SECTIONS_OK = ParseOutcome(
    status="ok",
    language="python",
    grammar_version="0.23",
    parser_version="1.0",
    sections=[Section(kind="function", name="a", start_line=1, end_line=1)],
)


@pytest.fixture
def world():
    log: list = []
    queue = FakeQueue(log)
    store = FakeArtifactStore(log)
    parser = FakeParser(log)
    state = FakeState()

    def build(config=None) -> ChunkerWorker:
        return ChunkerWorker(
            config=config or make_config(),
            queue=queue,
            store=store,
            parser=parser,
            state=state,
        )

    return log, queue, store, parser, state, build


def test_binding_cycle_order_and_contract(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"def a(): pass\n")
    parser.responses = [SECTIONS_OK]
    queue.incoming = [make_event()]

    assert build().run_once(timeout=0) is True

    assert log == [
        ("pop", "new_file"),
        ("get", "art-1"),
        ("parse", "src/a.py"),
        ("put_chunk", "src/a.py"),
        ("publish", "new_chunk", "src/a.py"),
        ("delete", "art-1"),
    ]
    _, message = queue.published[0]
    assert message["event_type"] == "new_chunk"
    assert message["stage"] == "embed"
    assert message["run_id"] == "run-1"
    assert message["chunk_count"] == 1
    # Chunk artifact carries parser/strategy provenance (spec 7.2).
    artifact = next(iter(store.chunks.values()))
    assert artifact["strategy"] == "logical-section"
    assert artifact["language"] == "python"
    assert artifact["parser_status"] == "ok"
    assert state.outcomes == []  # success is reported by the embedding worker


def test_no_next_pop_until_input_deleted(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"x = 1\n")
    store.sources["art-2"] = make_source(b"y = 2\n", _id="art-2", source_path="src/b.py")
    queue.incoming = [make_event(), make_event(event_id="evt-2", artifact_id="art-2",
                                               source_path="src/b.py")]
    worker = build()
    worker.run_once(timeout=0)
    worker.run_once(timeout=0)

    first_delete = log.index(("delete", "art-1"))
    second_pop = 1 + log[1:].index(("pop", "new_file"))
    assert first_delete < second_pop
    assert len(queue.published) == 2


def test_missing_artifact_fails_the_file(world):
    log, queue, store, parser, state, build = world
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert state.outcomes == [
        {"path": "src/a.py", "ok": False, "error": "source artifact missing"}
    ]
    assert queue.published == []


def test_unsupported_language_uses_fallback(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"plain text\n")
    parser.responses = [ParseOutcome(status="unsupported")]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    artifact = next(iter(store.chunks.values()))
    assert artifact["strategy"] == "text-fallback"
    assert artifact["parser_status"] == "unsupported"
    assert queue.published[0][1]["chunk_count"] == 1


def test_zero_chunk_file_still_publishes_event(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"   \n\n")
    parser.responses = [ParseOutcome(status="ok", sections=[])]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    # The completion contract requires exactly one new_chunk event per file,
    # even when there is nothing to embed.
    assert queue.published[0][1]["chunk_count"] == 0
    assert state.outcomes == []


def test_permanent_parser_failure_reports_and_cleans_up(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"x = 1\n")
    parser.responses = [ParserError("bad request", transient=False)]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert state.outcomes[0]["ok"] is False
    assert "bad request" in state.outcomes[0]["error"]
    assert queue.published == []
    assert ("delete", "art-1") in log  # run-level retry re-dispatches the file


def test_transient_parser_failure_is_retried_in_place(world):
    log, queue, store, parser, state, build = world
    store.sources["art-1"] = make_source(b"def a(): pass\n")
    parser.responses = [
        ParserError("timed out", transient=True),
        SECTIONS_OK,
    ]
    queue.incoming = [make_event()]

    build().run_once(timeout=0)

    assert [entry for entry in log if entry[0] == "parse"] == [
        ("parse", "src/a.py"),
        ("parse", "src/a.py"),
    ]
    assert len(queue.published) == 1
    assert state.outcomes == []


def test_orphan_reconciliation_skips_referenced_artifacts(world):
    log, queue, store, parser, state, build = world
    store.old = ["orphan-1", "referenced-2", "orphan-3"]
    queue.referenced = {"referenced-2"}

    removed = reconcile_source_artifacts(
        store=store, queue=queue, queue_name="new_file", max_age_seconds=3600
    )

    assert removed == 2
    assert sorted(store.deleted) == ["orphan-1", "orphan-3"]
