"""Parser routing: which parse service handles a given file (spec §3.3/§3.4
extended for prose documents).

Both parse services share the same ``/v1/parse`` contract, so routing is just
client selection by extension. Prose extensions mirror the text parser
service's registry — that service remains the authority: anything it doesn't
recognize still returns ``unsupported`` and takes the chunker's documented
fallback. When no text parser URL is configured, everything goes to the
Tree-sitter service (previous behavior, unchanged).
"""
from __future__ import annotations

from typing import Protocol

DEFAULT_PROSE_EXTENSIONS: tuple[str, ...] = (
    ".md",
    ".markdown",
    ".mdx",
    ".rst",
    ".txt",
)


class Parser(Protocol):
    def parse(self, *, path: str, content: str): ...


def _extension(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[-1]


class ParserRouter:
    def __init__(
        self,
        code_parser: Parser,
        prose_parser: Parser,
        *,
        prose_extensions: tuple[str, ...] = DEFAULT_PROSE_EXTENSIONS,
    ):
        self._code = code_parser
        self._prose = prose_parser
        self._prose_extensions = frozenset(ext.lower() for ext in prose_extensions)

    def parse(self, *, path: str, content: str):
        if _extension(path).lower() in self._prose_extensions:
            return self._prose.parse(path=path, content=content)
        return self._code.parse(path=path, content=content)
