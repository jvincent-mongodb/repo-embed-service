"""Effective per-branch inventory and inventory-snapshot diffs (spec §5, §6.1).

The inventory is authoritative for which branches and paths are indexed. Each
branch's *effective* inventory (shared settings plus branch overrides) is
compared with the branch's last successfully applied snapshot; any previously
included coverage that disappeared is purged from Atlas before Git change
comparison runs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import Inventory
from .paths import is_within


@dataclass(frozen=True)
class EffectiveInventory:
    include_paths: tuple[str, ...]
    exclude_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "include_paths": list(self.include_paths),
            "exclude_paths": list(self.exclude_paths),
        }

    @staticmethod
    def from_dict(data: dict) -> "EffectiveInventory":
        return EffectiveInventory(
            include_paths=tuple(data.get("include_paths") or ()),
            exclude_paths=tuple(data.get("exclude_paths") or ()),
        )


def effective_inventory(inv: Inventory, branch: str) -> EffectiveInventory:
    """Resolve a branch's effective inventory: branch entries override the
    shared path settings (spec §5)."""
    entry = inv.branches[branch]
    includes = entry.include_paths if entry.include_paths is not None else inv.include_paths
    excludes = entry.exclude_paths if entry.exclude_paths is not None else inv.exclude_paths
    return EffectiveInventory(include_paths=tuple(includes), exclude_paths=tuple(excludes))


def in_scope(inv: EffectiveInventory, path: str) -> bool:
    """A file path is in scope when it lies under an include root and does not
    lie under any exclude path."""
    included = any(is_within(path, root) for root in inv.include_paths)
    excluded = any(is_within(path, ex) for ex in inv.exclude_paths)
    return included and not excluded


@dataclass(frozen=True)
class PurgeSpec:
    """A subtree whose chunks must be deleted. ``keep`` lists still-included
    subroots beneath ``root`` whose chunks must survive the purge (partial
    coverage narrowing, e.g. ``[src]`` -> ``[src/app]``)."""

    root: str
    keep: tuple[str, ...] = field(default=())


def removed_inventory_paths(
    old: EffectiveInventory | None, new: EffectiveInventory
) -> list[PurgeSpec]:
    """Coverage present in ``old`` but gone in ``new``.

    Two sources of removal:
      1. a previously configured include-path entry that no new include root
         covers (spec §6.1 step 2), and
      2. a newly added exclude path that carves previously indexed content out
         of a still-included root.

    TODO: removing an *exclude* entry makes previously excluded paths eligible,
    but unchanged files under them are never dispatched (the Git diff does not
    surface them, and no purge applies). Add a way to trigger an ad-hoc run
    scoped to a newly un-excluded path so it gets indexed without a full
    reindex of the branch.
    """
    if old is None:
        return []

    purges: list[PurgeSpec] = []
    for root in old.include_paths:
        if any(is_within(root, ex) for ex in old.exclude_paths):
            continue  # was never in scope
        covered = any(is_within(root, n) for n in new.include_paths)
        if covered:
            continue
        keep = tuple(
            n
            for n in new.include_paths
            if n != root
            and is_within(n, root)
            and not any(is_within(n, ex) for ex in new.exclude_paths)
        )
        purges.append(PurgeSpec(root=root, keep=keep))

    covered_purge_roots = [p.root for p in purges]
    for ex in new.exclude_paths:
        newly_excluded = (
            any(is_within(ex, n) for n in new.include_paths)
            and any(is_within(ex, r) for r in old.include_paths)
            and not any(is_within(ex, oe) for oe in old.exclude_paths)
        )
        if newly_excluded and not any(is_within(ex, r) for r in covered_purge_roots):
            purges.append(PurgeSpec(root=ex))
    return purges
