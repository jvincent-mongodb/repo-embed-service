"""Section tree model and shared section-building machinery.

The JSON contract is identical to the Tree-sitter service's, so the chunker
worker cannot tell prose from code: ``kind``, ``name``, 1-based inclusive
``start_line``/``end_line``, nested ``children``. Two best practices live
here so every format parser gets them:

- Heading sections span their whole subtree (a section ends where the next
  heading of the same or higher level begins), so the chunker preserves a
  complete topic as one chunk by default.
- Blank-line-separated paragraph blocks are emitted as leaf children. When a
  size target forces a split, the chunker then breaks at paragraph boundaries
  instead of blind line windows; without a size target, paragraph children
  change nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Section:
    """A structural document section. Line numbers are 1-based inclusive."""

    kind: str
    start_line: int
    end_line: int
    name: str | None = None
    children: list["Section"] = field(default_factory=list)
    # Lines occupied by the section's own heading marker (1..3): excluded
    # from paragraph detection. Internal only — not serialized.
    heading_span: int = field(default=1, repr=False)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "name": self.name,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class ParseOutcome:
    status: str  # ok | unsupported | failed
    language: str | None = None
    grammar_version: str | None = None  # always None: prose formats are unversioned
    parser_version: str | None = None
    sections: tuple[Section, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "language": self.language,
            "grammar_version": self.grammar_version,
            "parser_version": self.parser_version,
            "sections": [section.to_dict() for section in self.sections],
            "error": self.error,
        }


def build_tree(headings: list[tuple[int, int, str, int]], total_lines: int) -> list[Section]:
    """Build a section tree from heading events.

    ``headings`` is a list of ``(start_line, level, name, heading_span)``,
    1-based, in document order. A section ends on the line before the next
    heading of the same or higher level, or at end of document.
    """
    roots: list[Section] = []
    stack: list[tuple[int, Section]] = []
    for index, (start_line, level, name, span) in enumerate(headings):
        end_line = total_lines
        for next_start, next_level, _, _ in headings[index + 1 :]:
            if next_level <= level:
                end_line = next_start - 1
                break
        node = Section(
            kind="heading",
            name=name,
            start_line=start_line,
            end_line=end_line,
            heading_span=span,
        )
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1].children.append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def add_paragraph_children(
    sections: list[Section],
    lines: list[str],
    protected: list[tuple[int, int]],
) -> None:
    """Attach blank-line-separated paragraph blocks as leaf children within
    each section's own text (its range minus child-section ranges), skipping
    protected ranges (code fences, literal blocks) and heading lines.
    Mutates the tree in place."""

    def paragraphs_in(start: int, end: int, skip: list[tuple[int, int]]) -> list[Section]:
        blocks: list[Section] = []
        block_start: int | None = None
        for lineno in range(start, end + 1):
            blocked = any(a <= lineno <= b for a, b in skip) or any(
                a <= lineno <= b for a, b in protected
            )
            if blocked or not lines[lineno - 1].strip():
                if block_start is not None:
                    blocks.append(
                        Section(kind="paragraph", start_line=block_start,
                                end_line=lineno - 1)
                    )
                    block_start = None
                continue
            if block_start is None:
                block_start = lineno
        if block_start is not None:
            blocks.append(Section(kind="paragraph", start_line=block_start, end_line=end))
        return blocks

    def visit(section: Section) -> None:
        for child in section.children:
            visit(child)
        own_heading_end = section.start_line + section.heading_span - 1
        child_ranges = [(c.start_line, c.end_line) for c in section.children]
        paragraphs = paragraphs_in(
            own_heading_end + 1, section.end_line, child_ranges
        )
        section.children.extend(paragraphs)
        section.children.sort(key=lambda c: (c.start_line, c.end_line))

    for root in sections:
        visit(root)
