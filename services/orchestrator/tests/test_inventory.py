from repo_embed_orchestrator.config import Inventory
from repo_embed_orchestrator.inventory import (
    EffectiveInventory,
    PurgeSpec,
    effective_inventory,
    in_scope,
    removed_inventory_paths,
)


def _inv(**kwargs) -> Inventory:
    base = {"include_paths": ["src"], "branches": {"main": {}}}
    base.update(kwargs)
    return Inventory.model_validate(base)


def test_branch_inherits_shared_paths():
    inv = _inv()
    eff = effective_inventory(inv, "main")
    assert eff.include_paths == ("src",)
    assert eff.exclude_paths == ()


def test_branch_overrides_shared_paths():
    inv = _inv(
        exclude_paths=["src/experimental"],
        branches={
            "main": {"include_paths": ["src", "tools"], "exclude_paths": ["tools/tmp"]},
            "release": {},
        },
    )
    eff = effective_inventory(inv, "main")
    assert eff.include_paths == ("src", "tools")
    assert eff.exclude_paths == ("tools/tmp",)  # explicit branch override wins
    inherited = effective_inventory(inv, "release")
    assert inherited.exclude_paths == ("src/experimental",)  # unset means inherit


def test_in_scope_respects_excludes_on_segment_boundaries():
    inv = EffectiveInventory(("src",), ("src/experimental",))
    assert in_scope(inv, "src/app/main.py")
    assert not in_scope(inv, "src/experimental/x.py")
    assert in_scope(inv, "src/experimental-plus/x.py")
    assert not in_scope(inv, "tools/x.py")


def test_no_prior_snapshot_means_no_purge():
    assert removed_inventory_paths(None, EffectiveInventory(("src",))) == []


def test_removed_include_entry_is_purged():
    old = EffectiveInventory(("src", "tools"))
    new = EffectiveInventory(("src",))
    assert removed_inventory_paths(old, new) == [PurgeSpec(root="tools")]


def test_partial_narrowing_keeps_covered_subroots():
    old = EffectiveInventory(("src",))
    new = EffectiveInventory(("src/app",))
    assert removed_inventory_paths(old, new) == [
        PurgeSpec(root="src", keep=("src/app",))
    ]


def test_broadening_purges_nothing():
    old = EffectiveInventory(("src/app",))
    new = EffectiveInventory(("src",))
    assert removed_inventory_paths(old, new) == []


def test_newly_added_exclude_is_purged():
    old = EffectiveInventory(("src",), ())
    new = EffectiveInventory(("src",), ("src/generated",))
    assert removed_inventory_paths(old, new) == [PurgeSpec(root="src/generated")]


def test_sibling_prefix_is_not_a_removal():
    # src/toolshed staying indexed must not be affected by src/tools removal.
    old = EffectiveInventory(("src/tools", "src/toolshed"))
    new = EffectiveInventory(("src/toolshed",))
    assert removed_inventory_paths(old, new) == [PurgeSpec(root="src/tools")]
