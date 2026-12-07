"""Format dispatch and the parse outcome contract (mirrors the Tree-sitter
service so the chunker worker treats both identically).

Outcomes are reported, never raised: ``unsupported`` for extensions outside
the registry (the chunker applies its documented fallback), ``failed`` for
parser errors, ``ok`` otherwise. ``grammar_version`` is always null — prose
formats have no versioned grammar; ``parser_version`` carries this package's
version so chunk provenance stays complete (spec §7.2).
"""
from __future__ import annotations

import importlib.metadata
import logging

from . import markdown, rst, text
from .registry import format_for_path, supported_extensions
from .sections import ParseOutcome, Section

log = logging.getLogger("repo_embed_textparse.parser")

_PARSERS = {
    "markdown": markdown.parse_markdown,
    "rst": rst.parse_rst,
    "text": text.parse_text,
}


class TextParser:
    def __init__(self):
        self.parser_version = importlib.metadata.version("repo-embed-textparse")

    @property
    def supported_extensions(self) -> tuple[str, ...]:
        return supported_extensions()

    def parse(self, *, path: str, content: str) -> ParseOutcome:
        fmt = format_for_path(path)
        if fmt is None:
            return ParseOutcome(status="unsupported")
        try:
            sections = _PARSERS[fmt](content)
        except Exception as exc:
            log.exception("parse_failed", extra={"path": path})
            return ParseOutcome(
                status="failed",
                language=fmt,
                parser_version=self.parser_version,
                error=(str(exc) or type(exc).__name__)[:300],
            )
        return ParseOutcome(
            status="ok",
            language=fmt,
            parser_version=self.parser_version,
            sections=tuple(sections),
        )
