"""Client for the internal Tree-sitter FastAPI service (spec §3.3, §7.1).

Versioned HTTP boundary: ``POST {base_url}/v1/parse`` with the source path and
content; the service maps the extension to a grammar via its language registry
and returns structural sections with 1-based inclusive line ranges and
hierarchy metadata. The caller awaits the response — no fire-and-forget.

Response contract::

    {
      "status": "ok" | "unsupported" | "failed",
      "language": str | null,
      "grammar_version": str | null,
      "parser_version": str | null,
      "sections": [{"kind", "name", "start_line", "end_line",
                    "children": [...]}],
      "error": str | null
    }

``unsupported`` and ``failed`` statuses take the documented fallback path in
the chunker (deterministic text splitter, spec §7.2).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from .chunker import Section


class ParserError(Exception):
    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass
class ParseOutcome:
    status: str
    language: str | None = None
    grammar_version: str | None = None
    parser_version: str | None = None
    sections: list[Section] = field(default_factory=list)
    error: str | None = None

    @staticmethod
    def from_dict(data: dict) -> "ParseOutcome":
        return ParseOutcome(
            status=data.get("status", "failed"),
            language=data.get("language"),
            grammar_version=data.get("grammar_version"),
            parser_version=data.get("parser_version"),
            sections=[Section.from_dict(s) for s in data.get("sections") or []],
            error=data.get("error"),
        )


class TreeSitterClient:
    def __init__(self, base_url: str, *, timeout: float = 60.0, client=None):
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)

    def parse(self, *, path: str, content: str) -> ParseOutcome:
        try:
            response = self._client.post(
                f"{self._base_url}/v1/parse",
                json={"path": path, "content": content},
            )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise ParserError(f"tree-sitter service unreachable: {exc}", transient=True) from exc
        if response.status_code >= 500:
            raise ParserError(
                f"tree-sitter service HTTP {response.status_code}", transient=True
            )
        if response.status_code != 200:
            raise ParserError(
                f"tree-sitter service HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        return ParseOutcome.from_dict(response.json())
