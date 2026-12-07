"""Format registry (mirrors the Tree-sitter service's language registry).

Maps a file extension to a prose format: Markdown/MDX, reStructuredText, or
plain text. Extension detection is the documented initial mechanism, keyed
the same way as the code grammar registry so the chunker's routing table can
mirror it. Anything outside the registry returns ``unsupported`` and takes
the chunker's documented fallback path.
"""
from __future__ import annotations

FORMATS = ("markdown", "rst", "text")

_BY_EXTENSION: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdx": "markdown",
    ".rst": "rst",
    ".txt": "text",
}


def format_for_path(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return None
    extension = "." + name.rsplit(".", 1)[-1]
    return _BY_EXTENSION.get(extension.lower())


def supported_extensions() -> tuple[str, ...]:
    return tuple(sorted(_BY_EXTENSION))
