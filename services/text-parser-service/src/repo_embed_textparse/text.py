"""Plain-text parser.

There is no reliable structure in .txt, so the documented deterministic
behavior is flat paragraph blocks (blank-line separated) as sibling sections
— the same leaves the other formats produce under their headings. That gives
the chunker paragraph boundaries to split at when a size target is set, and
one whole-document chunk when it is not.
"""
from __future__ import annotations

from .sections import Section


def parse_text(content: str) -> list[Section]:
    lines = content.splitlines()
    if not lines:
        return []
    root = Section(kind="document", start_line=1, end_line=len(lines), heading_span=0)
    block_start: int | None = None
    for i, line in enumerate(lines):
        lineno = i + 1
        if line.strip():
            if block_start is None:
                block_start = lineno
            continue
        if block_start is not None:
            root.children.append(
                Section(kind="paragraph", start_line=block_start, end_line=lineno - 1)
            )
            block_start = None
    if block_start is not None:
        root.children.append(
            Section(kind="paragraph", start_line=block_start, end_line=len(lines))
        )
    return [root]
