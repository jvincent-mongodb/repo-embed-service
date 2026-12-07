"""Logical-section chunk post-processing (spec §7.2).

Policy:
- Preserve a whole logical section by default; no size target is applied
  unless ``chunking.max_tokens`` is explicitly set.
- When a size target is set, split oversized sections at progressively smaller
  syntax-aware boundaries (child sections) where possible, falling back to
  deterministic line windows for oversized leaves.
- Content outside any section (imports, module-level code) is preserved as
  gap chunks, so no source text is silently dropped.
- Unsupported languages and parse failures use the deterministic text-based
  fallback splitter (same line windows over the whole file).
- Overlap is applied only when splitting by size, and is independently
  configurable.
- Empty and whitespace-only chunks are skipped; zero-length embeddings are
  never produced downstream.
- Source text is preserved faithfully; the only normalization is the UTF-8
  decode performed when the source artifact is read.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import ChunkRecord
from .tokens import TokenCounter


@dataclass
class Section:
    """A structural code section returned by the Tree-sitter service.
    Line numbers are 1-based and inclusive."""

    kind: str
    start_line: int
    end_line: int
    name: str | None = None
    children: list["Section"] = field(default_factory=list)

    @staticmethod
    def from_dict(data: dict) -> "Section":
        return Section(
            kind=data.get("kind") or "section",
            name=data.get("name"),
            start_line=int(data["start_line"]),
            end_line=int(data["end_line"]),
            children=[Section.from_dict(c) for c in data.get("children") or []],
        )


def plan_chunks(
    source: str,
    sections: list[Section] | None,
    *,
    max_tokens: int | None,
    overlap_tokens: int,
    counter: TokenCounter,
) -> tuple[list[ChunkRecord], str]:
    """Build embedding-ready chunks. Returns ``(chunks, strategy)`` where
    strategy is ``logical-section`` or ``text-fallback``."""
    lines = source.splitlines(keepends=True)
    if sections:
        raw = _chunks_from_sections(
            sections, lines,
            max_tokens=max_tokens, overlap_tokens=overlap_tokens, counter=counter,
        )
        strategy = "logical-section"
    else:
        raw = _line_windows(
            lines, 1, len(lines),
            max_tokens=max_tokens, overlap_tokens=overlap_tokens, counter=counter,
            section=None,
        )
        strategy = "text-fallback"
    # Skip empty chunks; never emit zero-length content (spec §7.2).
    kept = [c for c in raw if c.content.strip()]
    return [
        ChunkRecord(
            index=i,
            content=c.content,
            start_line=c.start_line,
            end_line=c.end_line,
            section=c.section,
        )
        for i, c in enumerate(kept)
    ], strategy


def _chunks_from_sections(
    sections: list[Section],
    lines: list[str],
    *,
    max_tokens: int | None,
    overlap_tokens: int,
    counter: TokenCounter,
) -> list[ChunkRecord]:
    out: list[ChunkRecord] = []
    cursor = 1
    for section in sorted(sections, key=lambda s: (s.start_line, s.end_line)):
        if section.start_line > cursor:
            out.extend(
                _line_windows(
                    lines, cursor, section.start_line - 1,
                    max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                    counter=counter, section=None,
                )
            )
        out.extend(
            _section_chunks(
                section, lines,
                max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                counter=counter, ancestors=[],
            )
        )
        cursor = max(cursor, section.end_line + 1)
    if cursor <= len(lines):
        out.extend(
            _line_windows(
                lines, cursor, len(lines),
                max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                counter=counter, section=None,
            )
        )
    return out


def _section_chunks(
    section: Section,
    lines: list[str],
    *,
    max_tokens: int | None,
    overlap_tokens: int,
    counter: TokenCounter,
    ancestors: list[Section],
) -> list[ChunkRecord]:
    meta = {
        "name": section.name,
        "kind": section.kind,
        # Hierarchy context so each chunk is understandable independently.
        "hierarchy": [a.name for a in ancestors if a.name],
    }
    text = "".join(lines[section.start_line - 1 : section.end_line])
    if max_tokens is None or counter.count(text) <= max_tokens:
        return [ChunkRecord(-1, text, section.start_line, section.end_line, meta)]

    children = sorted(section.children, key=lambda c: (c.start_line, c.end_line))
    if not children:
        # Oversized leaf: no smaller syntax boundary exists; split by lines.
        return _line_windows(
            lines, section.start_line, section.end_line,
            max_tokens=max_tokens, overlap_tokens=overlap_tokens,
            counter=counter, section=meta,
        )

    out: list[ChunkRecord] = []
    cursor = section.start_line
    for child in children:
        if child.start_line > cursor:
            # Section body between children (signature, comments, fields).
            out.extend(
                _line_windows(
                    lines, cursor, child.start_line - 1,
                    max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                    counter=counter, section=meta,
                )
            )
        out.extend(
            _section_chunks(
                child, lines,
                max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                counter=counter, ancestors=ancestors + [section],
            )
        )
        cursor = max(cursor, child.end_line + 1)
    if cursor <= section.end_line:
        out.extend(
            _line_windows(
                lines, cursor, section.end_line,
                max_tokens=max_tokens, overlap_tokens=overlap_tokens,
                counter=counter, section=meta,
            )
        )
    return out


def _line_windows(
    lines: list[str],
    start: int,
    end: int,
    *,
    max_tokens: int | None,
    overlap_tokens: int,
    counter: TokenCounter,
    section: dict | None,
) -> list[ChunkRecord]:
    """Deterministic line-based windows over ``lines[start..end]`` (1-based,
    inclusive). With ``max_tokens`` unset, the whole range is one chunk.
    When splitting, each window after the first repeats a trailing suffix of
    the previous window worth at most ``overlap_tokens``."""
    if start > end:
        return []
    if max_tokens is None:
        return [ChunkRecord(-1, "".join(lines[start - 1 : end]), start, end, section)]

    spans: list[tuple[int, int]] = []
    cur = start
    cur_tokens = 0
    i = start
    while i <= end:
        line_tokens = counter.count(lines[i - 1])
        if cur_tokens + line_tokens <= max_tokens:
            cur_tokens += line_tokens
            i += 1
            continue
        if i == cur:
            # A single line exceeds the target: emit it alone so the loop
            # always makes progress.
            spans.append((cur, i))
            cur = i + 1
            i += 1
            cur_tokens = 0
            continue
        spans.append((cur, i - 1))
        new_cur = i
        carried = 0
        if overlap_tokens > 0:
            j = i - 1
            while j >= cur and carried + counter.count(lines[j - 1]) <= overlap_tokens:
                carried += counter.count(lines[j - 1])
                new_cur = j
                j -= 1
        if new_cur <= cur:
            # The whole previous window fits in the overlap budget; carrying
            # it would loop forever, so force progress instead.
            new_cur = cur + 1
            carried = counter.count(lines[new_cur - 1]) if new_cur < i else 0
        cur = new_cur
        cur_tokens = carried
    if cur <= end:
        spans.append((cur, end))
    return [
        ChunkRecord(-1, "".join(lines[s - 1 : e]), s, e, section) for s, e in spans
    ]
