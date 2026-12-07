"""reStructuredText structure parser tests.

Cover: underline and overline heading styles, docutils-style level assignment
by first appearance, the column-0 constraint protecting literal blocks and
directives, blank-line-before-title rule, transitions, and ranges.
"""
from __future__ import annotations

from repo_embed_textparse.rst import parse_rst

DOC = """\
==========
Guide
==========

Intro text here.

Install
=======

Run this::

    pip install thing
    ----
    not a heading

Usage
=====

Some text.

Advanced
--------

Other text.
"""


def test_underline_headings_with_docutils_levels():
    tree = parse_rst(DOC)
    (guide,) = [s for s in tree if s.kind == "heading"]

    # Overline "=" is level 1; "=" underline is level 2 (Install and Usage
    # share it, so they are siblings); "-" underline is level 3 (Advanced
    # nests under Usage).
    assert (guide.name, guide.start_line) == ("Guide", 1)
    headings = _flatten(tree)
    names = [name for name, _, _ in headings]
    assert names == ["Guide", "Install", "Usage", "Advanced"]
    usage = next(c for c in guide.children if c.name == "Usage")
    assert [c.name for c in usage.children if c.kind == "heading"] == ["Advanced"]


def _flatten(sections):
    out = []
    for s in sections:
        if s.kind == "heading":
            out.append((s.name, s.start_line, s.end_line))
            out.extend(_flatten(s.children))
    return out


def test_ranges_span_subtrees():
    tree = parse_rst(DOC)
    guide = tree[0]
    assert (guide.start_line, guide.end_line) == (1, 24)
    install = next(c for c in guide.children if c.name == "Install")
    assert (install.start_line, install.end_line) == (7, 15)


def test_literal_block_produces_no_phantom_headings():
    # The indented "----" / "not a heading" inside the literal block must not
    # create sections (column-0 constraint).
    tree = parse_rst(DOC)
    names = [name for name, _, _ in _flatten(tree)]
    assert "not a heading" not in names


def test_transition_is_not_a_heading():
    tree = parse_rst("First paragraph.\n\n----\n\nSecond paragraph.\n")
    assert [s for s in tree if s.kind == "heading"] == []


def test_directive_body_is_plain_content():
    content = (
        "Title\n=====\n\n.. code-block:: python\n\n   def f():\n"
        "       pass\n   -------\n\ntail\n"
    )
    tree = parse_rst(content)
    names = [name for name, _, _ in _flatten(tree)]
    assert names == ["Title"]


def test_overline_and_underline_styles_are_distinct_levels():
    content = "=====\nPart\n=====\n\nChap\n====\n\nSec\n----\n"
    tree = parse_rst(content)
    (part,) = [s for s in tree if s.kind == "heading"]
    assert part.name == "Part"
    # "Chap" uses the same char as the overline style but underline-only:
    # a different style per docutils, so it nests beneath Part.
    assert [c.name for c in part.children if c.kind == "heading"] == ["Chap"]


def test_paragraph_children_exist_for_splitting():
    # Heading spans 2 lines (title + underline); paragraphs start at line 4.
    tree = parse_rst("T\n==\n\npara one.\n\npara two.\n")
    (t,) = tree
    paragraphs = [c for c in t.children if c.kind == "paragraph"]
    assert [(p.start_line, p.end_line) for p in paragraphs] == [(4, 4), (6, 6)]


def test_empty_document():
    assert parse_rst("") == []
