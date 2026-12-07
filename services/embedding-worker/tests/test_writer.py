"""Chunk writer tests (spec §6.3, §8).

Cover: idempotent upsert keyed by the deterministic chunk _id (ReplaceOne
with upsert), and bounded bulk writes.
"""
from __future__ import annotations

from repo_embed_embedder.models import build_chunk_records
from repo_embed_embedder.writer import BULK_WRITE_LIMIT, MongoChunkWriter

from fakes import make_chunk, make_chunk_artifact


class FakeCollection:
    def __init__(self):
        self.batches: list[list] = []

    def bulk_write(self, ops, *, ordered):
        self.batches.append(list(ops))


def make_docs(count: int) -> list[dict]:
    artifact = make_chunk_artifact(chunks=[make_chunk(i) for i in range(count)])
    return build_chunk_records(
        artifact, [[float(i)] for i in range(count)], model="m", dimensions=1
    )


def test_writes_are_idempotent_upserts_on_deterministic_ids():
    collection = FakeCollection()
    writer = MongoChunkWriter(collection)

    assert writer.write_chunks(make_docs(3)) == 3

    ops = collection.batches[0]
    assert len(ops) == 3
    for op in ops:
        assert op._upsert is True
        assert op._filter == {"_id": op._doc["_id"]}


def test_rewrite_produces_identical_ids():
    first, second = FakeCollection(), FakeCollection()

    MongoChunkWriter(first).write_chunks(make_docs(2))
    MongoChunkWriter(second).write_chunks(make_docs(2))

    ids = lambda c: sorted(op._doc["_id"] for op in c.batches[0])
    assert ids(first) == ids(second)


def test_bulk_writes_are_bounded():
    collection = FakeCollection()
    writer = MongoChunkWriter(collection)
    total = BULK_WRITE_LIMIT * 2 + 7

    assert writer.write_chunks(make_docs(total)) == total

    assert [len(batch) for batch in collection.batches] == [
        BULK_WRITE_LIMIT,
        BULK_WRITE_LIMIT,
        7,
    ]


def test_empty_write_is_a_noop():
    collection = FakeCollection()

    assert MongoChunkWriter(collection).write_chunks([]) == 0
    assert collection.batches == []
