"""Markdown / MDX structure parser.

Best practices implemented (deterministic, line-accurate, no dependencies):

- ATX (``#`` … ``######``) and setext (``===`` / ``---`` underline) headings,
  nested into a hierarchy by level.
- Fenced code blocks (``` or ~~~, CommonMark rules: up to 3 leading spaces,
  closing fence at least as long as the opener) are protected regions —
  heading-shaped lines inside them never create sections.
- YAML frontmatter is a protected region (no headings detected within).
- Closing ATX hash runs require a preceding space, so ``# C#`` keeps its
  full name (CommonMark).
- Everything else (lists, tables, JSX components in MDX) is ordinary text and
  stays inside its enclosing section.
"""
from __future__ import annotations

import re

from .sections import Section, add_paragraph_children, build_tree

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_ATX_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")


def _protected_ranges(lines: list[str]) -> list[tuple[int, int]]:
    """1-based inclusive ranges that must not yield headings: YAML
    frontmatter and fenced code blocks."""
    ranges: list[tuple[int, int]] = []
    n = len(lines)
    start = 0
    if n and lines[0].strip() == "---":
        for j in range(1, n):
            if lines[j].strip() in ("---", "..."):
                ranges.append((1, j + 1))
                start = j + 1
                break
    i = start
    while i < n:
        match = _FENCE_OPEN_RE.match(lines[i])
        if not match:
            i += 1
            continue
        fence = match.group(1)
        close_re = re.compile(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$")
        j = i + 1
        while j < n and not close_re.match(lines[j]):
            j += 1
        end = j if j < n else n - 1  # unclosed fence runs to end of document
        ranges.append((i + 1, end + 1))
        i = end + 1
    return ranges


def _headings(lines: list[str], protected: list[tuple[int, int]]) -> list[tuple[int, int, str, int]]:
    """Heading events as (start_line, level, name, heading_span), 1-based."""

    def is_protected(lineno: int) -> bool:
        return any(a <= lineno <= b for a, b in protected)

    events: list[tuple[int, int, str, int]] = []
    for i, line in enumerate(lines):
        lineno = i + 1
        if is_protected(lineno):
            continue
        atx = _ATX_RE.match(line)
        if atx:
            events.append((lineno, len(atx.group(1)), atx.group(2), 1))
            continue
        setext = _SETEXT_RE.match(line)
        if setext and i > 0 and not is_protected(lineno - 1):
            text = lines[i - 1]
            if (
                text.strip()
                and text == text.lstrip()  # indented lines are code, not titles
                and not _ATX_RE.match(text)
            ):
                level = 1 if setext.group(1).startswith("=") else 2
                events.append((lineno - 1, level, text.strip(), 2))
    return events


def parse_markdown(content: str) -> list[Section]:
    lines = content.splitlines()
    protected = _protected_ranges(lines)
    tree = build_tree(_headings(lines, protected), len(lines))
    add_paragraph_children(tree, lines, protected)
    return tree
