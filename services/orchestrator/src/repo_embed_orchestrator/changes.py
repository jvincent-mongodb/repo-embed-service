"""Git tree-diff interpretation (spec §6.1, §6.2).

Rename detection is disabled (``--no-renames``): a rename surfaces as a
deletion of the old path plus an addition of the new path, which the
orchestrator handles with the default purge-and-reindex behavior.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ChangeKind(Enum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    path: str


_STATUS_MAP = {
    "A": ChangeKind.ADDED,
    "M": ChangeKind.MODIFIED,
    "T": ChangeKind.MODIFIED,  # typechange: treat as modified content
    "D": ChangeKind.DELETED,
}


def parse_name_status_z(data: bytes) -> list[Change]:
    """Parse ``git diff-tree -r --no-renames --name-status -z`` output."""
    tokens = [t for t in data.decode("utf-8").split("\0") if t]
    if len(tokens) % 2 != 0:
        raise ValueError("malformed name-status output: unpaired status/path tokens")
    changes: list[Change] = []
    for i in range(0, len(tokens), 2):
        status, path = tokens[i], tokens[i + 1]
        kind = _STATUS_MAP.get(status[:1])
        if kind is None:
            raise ValueError(f"unsupported diff status {status!r} for path {path!r}")
        changes.append(Change(kind=kind, path=path))
    return changes
