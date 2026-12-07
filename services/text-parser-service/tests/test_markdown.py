"""Markdown structure parser tests.

Cover: ATX/setext headings, hierarchy, 1-based inclusive ranges spanning the
whole subtree, fenced-code and frontmatter protection, C#-style names,
MDX/JSX tolerance, and paragraph leaf children.
"""
from __future__ import annotations

from repo_embed_textparse.markdown import parse_markdown

DOC = """\
---
title: Demo
---
# Guide

Intro paragraph.

## Install

Run this:

```bash
# not a heading
pip install thing
```

More words.

## Usage

### Basic

Some text.

### Advanced

Other text.

# Reference

Tail.
"""


def test_heading_hierarchy_and_ranges():
    tree = parse_markdown(DOC)
    guide, reference = tree

    assert (guide.kind, guide.name) == ("heading", "Guide")
    assert (guide.start_line, guide.end_line) == (4, 28)
    assert (reference.name, reference.start_line, reference.end_line) == (
        "Reference", 29, 31
    )

    headings = [c for c in guide.children if c.kind == "heading"]
    install, usage = headings
    assert (install.name, install.start_line, install.end_line) == ("Install", 8, 18)
    assert (usage.name, usage.start_line, usage.end_line) == ("Usage", 19, 28)
    usage_headings = [c for c in usage.children if c.kind == "heading"]
    assert [c.name for c in usage_headings] == ["Basic", "Advanced"]


def test_fenced_code_is_protected():
    tree = parse_markdown(DOC)
    install = next(c for c in tree[0].children if c.name == "Install")
    descendants = [c.name for c in install.children if c.kind == "heading"]
    # "# not a heading" inside the bash fence created no section.
    assert "not a heading" not in descendants
    # And the fence lines (12-15) fall inside Install's range (preserved).
    assert install.start_line <= 12 and install.end_line >= 15


def test_frontmatter_creates_no_heading_and_is_not_inside_a_section():
    tree = parse_markdown(DOC)
    assert tree[0].start_line == 4  # frontmatter (lines 1-3) is a leading gap


def test_setext_headings():
    tree = parse_markdown("Title\n=====\n\nbody\n\nSub\n---\n\nmore\n")
    (title,) = [s for s in tree if s.kind == "heading"]
    assert (title.name, title.start_line, title.end_line) == ("Title", 1, 9)
    subs = [c for c in title.children if c.kind == "heading"]
    assert [s.name for s in subs] == ["Sub"]


def test_closing_hashes_and_csharp_names():
    tree = parse_markdown("# C# Guide ##\n\ntext\n# C#\n\nmore\n")
    assert [s.name for s in tree] == ["C# Guide", "C#"]


def test_hash_without_space_is_not_a_heading():
    tree = parse_markdown("#hashtag\n\ntext\n")
    assert [s for s in tree if s.kind == "heading"] == []


def test_mdx_jsx_is_plain_content():
    content = "# Page\n\nimport X from 'x'\n\n<Component prop=\"#nope\">\n\ntext\n"
    tree = parse_markdown(content)
    (page,) = [s for s in tree if s.kind == "heading"]
    assert page.name == "Page"
    assert page.end_line == 7


def test_unclosed_fence_runs_to_eof():
    tree = parse_markdown("# A\n\n```\n# fake\n")
    (a,) = [s for s in tree if s.kind == "heading"]
    assert a.end_line == 4
    assert all(c.name != "fake" for c in a.children)


def test_paragraph_children_for_size_splitting():
    tree = parse_markdown("# S\n\npara one.\n\npara two.\n")
    (s,) = tree
    paragraphs = [c for c in s.children if c.kind == "paragraph"]
    assert [(p.start_line, p.end_line) for p in paragraphs] == [(3, 3), (5, 5)]


def test_empty_document():
    assert parse_markdown("") == []
    assert parse_markdown("\n\n") == []
