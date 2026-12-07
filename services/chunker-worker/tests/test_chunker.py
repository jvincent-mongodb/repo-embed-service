"""Chunk post-processing tests (spec §7.2): logical-section boundaries,
size/overlap policy, deterministic fallback, empty-chunk skipping."""
from __future__ import annotations

from repo_embed_chunker.chunker import Section, plan_chunks
from repo_embed_chunker.tokens import HeuristicTokenCounter

COUNTER = HeuristicTokenCounter(chars_per_token=1.0)  # tokens == characters


def spans(chunks):
    return [(c.start_line, c.end_line) for c in chunks]


def test_whole_sections_preserved_by_default():
    source = "def a():\n    return 1\n\ndef b():\n    return 2\n"
    sections = [
        Section(kind="function", name="a", start_line=1, end_line=2),
        Section(kind="function", name="b", start_line=4, end_line=5),
    ]
    chunks, strategy = plan_chunks(
        source, sections, max_tokens=None, overlap_tokens=0, counter=COUNTER
    )
    assert strategy == "logical-section"
    assert [c.content for c in chunks] == ["def a():\n    return 1\n", "def b():\n    return 2\n"]
    assert chunks[0].section == {"name": "a", "kind": "function", "hierarchy": []}
    assert [c.index for c in chunks] == [0, 1]


def test_gap_content_is_preserved():
    source = "import os\n\ndef a():\n    return 1\n"
    sections = [Section(kind="function", name="a", start_line=3, end_line=4)]
    chunks, _ = plan_chunks(
        source, sections, max_tokens=None, overlap_tokens=0, counter=COUNTER
    )
    assert chunks[0].content == "import os\n\n"
    assert chunks[0].section is None
    assert chunks[1].content == "def a():\n    return 1\n"


def test_oversized_section_splits_at_child_boundaries():
    source = (
        "class C:\n"
        "    def m1(self):\n"
        "        return 1\n"
        "    def m2(self):\n"
        "        return 2\n"
    )
    klass = Section(
        kind="class", name="C", start_line=1, end_line=5,
        children=[
            Section(kind="method", name="m1", start_line=2, end_line=3),
            Section(kind="method", name="m2", start_line=4, end_line=5),
        ],
    )
    # Whole class = 78 tokens; each method = 39; split at the child boundary.
    chunks, strategy = plan_chunks(
        source, [klass], max_tokens=40, overlap_tokens=0, counter=COUNTER
    )
    assert strategy == "logical-section"
    assert [c.section["name"] for c in chunks] == ["C", "m1", "m2"]
    assert chunks[1].section["hierarchy"] == ["C"]
    assert chunks[2].section["hierarchy"] == ["C"]
    assert spans(chunks) == [(1, 1), (2, 3), (4, 5)]
    # No content lost or duplicated.
    assert "".join(c.content for c in chunks) == source


def test_oversized_leaf_splits_by_lines():
    source = "aaaa\nbbbb\ncccc\ndddd\n"
    sections = [Section(kind="function", name="f", start_line=1, end_line=4)]
    chunks, _ = plan_chunks(
        source, sections, max_tokens=10, overlap_tokens=0, counter=COUNTER
    )
    assert spans(chunks) == [(1, 2), (3, 4)]
    assert "".join(c.content for c in chunks) == source


def test_fallback_without_size_target_is_single_chunk():
    source = "anything\nat all\n"
    chunks, strategy = plan_chunks(
        source, None, max_tokens=None, overlap_tokens=0, counter=COUNTER
    )
    assert strategy == "text-fallback"
    assert len(chunks) == 1 and chunks[0].content == source


def test_fallback_applies_overlap_only_when_splitting():
    # 5 lines of 5 tokens each; window of 10 tokens holds 2 lines; overlap
    # of 5 tokens carries exactly one trailing line into the next window.
    source = "aaaa\n" * 5
    chunks, strategy = plan_chunks(
        source, None, max_tokens=10, overlap_tokens=5, counter=COUNTER
    )
    assert strategy == "text-fallback"
    assert spans(chunks) == [(1, 2), (2, 3), (3, 4), (4, 5)]


def test_single_over_limit_line_makes_progress():
    source = "x" * 100 + "\nshort\n"
    chunks, _ = plan_chunks(
        source, None, max_tokens=10, overlap_tokens=0, counter=COUNTER
    )
    assert spans(chunks) == [(1, 1), (2, 2)]


def test_empty_and_whitespace_chunks_are_skipped():
    chunks, _ = plan_chunks(
        "   \n\n\t\n", None, max_tokens=None, overlap_tokens=0, counter=COUNTER
    )
    assert chunks == []


def test_overlap_never_loops_when_window_fits_in_budget():
    # 2-token lines, 4-token window: a 2-line window fits entirely within the
    # 4-token overlap budget, which would re-start the same window forever.
    # The progress guard must force the next window forward instead.
    source = "a\n" * 3
    chunks, _ = plan_chunks(
        source, None, max_tokens=4, overlap_tokens=4, counter=COUNTER
    )
    assert spans(chunks) == [(1, 2), (2, 3)]
    assert "".join(c.content for c in chunks) == "a\n" * 4  # middle line overlaps
