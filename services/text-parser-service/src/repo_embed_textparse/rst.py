"""reStructuredText structure parser.

Best practices implemented (deterministic, line-accurate, heuristics noted):

- Both heading styles: underline-only (``Title`` + ``=====``) and
  overline+underline (``=====`` / ``Title`` / ``=====``).
- Heading level is assigned by order of first appearance of each adornment
  style (character + overline flag), matching docutils semantics — documents
  pick their own conventions.
- Adornment must be at least as long as the title (docutils rule), and both
  title and adornment must start in column 0. That one constraint keeps
  literal blocks (``::`` + indented body) and directive bodies from ever
  producing phantom headings, without tracking directive state.
- Underline-only titles must follow a blank line, the document start, or
  another heading — so tables and transitions (a lone ``----``) are never
  mistaken for headings.
- Directives (``.. code-block::`` etc.) and their bodies are ordinary text
  and stay inside their enclosing section.
"""
from __future__ import annotations

from .sections import Section, add_paragraph_children, build_tree

_ADORNMENT_CHARS = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def _adornment_len(line: str) -> int:
    """Length of the run if the line is a column-0 adornment, else 0."""
    if not line or line != line.lstrip():
        return 0
    stripped = line.rstrip()
    if len(stripped) >= 2 and stripped[0] in _ADORNMENT_CHARS and len(set(stripped)) == 1:
        return len(stripped)
    return 0


def _is_title(line: str) -> bool:
    return bool(line.strip()) and line == line.lstrip() and not line.startswith("..")


def _headings(lines: list[str]) -> list[tuple[int, int, str, int]]:
    """Heading events as (start_line, level, name, heading_span), 1-based."""
    n = len(lines)
    styles: dict[tuple[str, bool], int] = {}  # (char, overline) -> level
    events: list[tuple[int, int, str, int]] = []
    i = 0
    while i < n:
        over = _adornment_len(lines[i])
        # Overline + underline: adornment / title / same adornment.
        if (
            over
            and i + 2 < n
            and _is_title(lines[i + 1])
            and _adornment_len(lines[i + 2]) >= len(lines[i + 1].strip())
            and lines[i + 2].strip()[0] == lines[i].strip()[0]
        ):
            key = (lines[i].strip()[0], True)
            level = styles.setdefault(key, len(styles) + 1)
            events.append((i + 1, level, lines[i + 1].strip(), 3))
            i += 3
            continue
        # Underline-only: title followed by a sufficiently long adornment.
        if (
            _is_title(lines[i])
            and i + 1 < n
            and _adornment_len(lines[i + 1]) >= len(lines[i].strip())
            and (i == 0 or not lines[i - 1].strip() or _adornment_len(lines[i - 1]))
        ):
            key = (lines[i + 1].strip()[0], False)
            level = styles.setdefault(key, len(styles) + 1)
            events.append((i + 1, level, lines[i].strip(), 2))
            i += 2
            continue
        i += 1
    return events


def parse_rst(content: str) -> list[Section]:
    lines = content.splitlines()
    tree = build_tree(_headings(lines), len(lines))
    add_paragraph_children(tree, lines, protected=[])
    return tree
