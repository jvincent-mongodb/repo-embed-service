"""Canonical repository-relative paths and segment-safe matching (spec §6.1).

All path comparison in the pipeline matches on complete path-segment
boundaries, never raw string prefixes: ``src/tools`` must never match
``src/toolshed``.
"""
from __future__ import annotations


def canonicalize(path: str) -> str:
    """Normalize and validate a repository-relative path. Raises ValueError."""
    if not path or not path.strip():
        raise ValueError("path must be non-empty")
    if "\\" in path:
        raise ValueError(f"backslash is not allowed in repository paths: {path!r}")
    if path.startswith("/"):
        raise ValueError(f"path must be repository-relative, got absolute: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"malformed repository path: {path!r}")
    return path


def is_within(path: str, root: str) -> bool:
    """True if ``path == root`` or ``path`` lies under ``root`` on complete
    path-segment boundaries."""
    return path == root or path.startswith(root + "/")
