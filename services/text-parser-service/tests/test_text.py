"""Plain-text parser tests: flat deterministic paragraph blocks."""
from __future__ import annotations

from repo_embed_textparse.text import parse_text


def test_whole_document_root_with_paragraph_children():
    (root,) = parse_text("one\ntwo\n\nthree\n")
    assert (root.kind, root.start_line, root.end_line) == ("document", 1, 4)
    assert [(p.start_line, p.end_line) for p in root.children] == [(1, 2), (4, 4)]
    assert all(p.kind == "paragraph" for p in root.children)


def test_single_paragraph_document():
    (root,) = parse_text("all\none\nblock\n")
    assert [(p.start_line, p.end_line) for p in root.children] == [(1, 3)]


def test_empty_document():
    assert parse_text("") == []
    (root,) = parse_text("\n\n")
    assert root.children == []
