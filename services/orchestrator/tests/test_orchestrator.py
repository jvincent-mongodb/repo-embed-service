"""Orchestrator behavior tests with in-memory fakes (spec §11, §12).

Cover: initial index, no-op second run, modify/delete/rename handling,
inventory-removal purge ordering and failure semantics, retry-safe failure
behavior, force-push tree comparison, full reconciliation, lease conflicts,
and per-branch cursor isolation.
"""
from __future__ import annotations

import pytest

from repo_embed_orchestrator.changes import Change, ChangeKind
from repo_embed_orchestrator.config import Config
from repo_embed_orchestrator.git import GitError
from repo_embed_orchestrator.orchestrator import Orchestrator

from fakes import (
    FakeEventQueue,
    FakeGit,
    InMemoryArtifactStore,
    InMemoryChunkStore,
    InMemoryStateStore,
)

REPO = "repo-1"


def make_config(**overrides) -> Config:
    base = {
        "repository_url": "https://example.com/repo.git",
        "repository_id": REPO,
        "inventory": {"include_paths": ["src"], "branches": {"main": {}}},
        "atlas": {
            "uri": "env:ATLAS_URI",
            "database": "db",
            "chunk_collection": "chunks",
            "state_collection": "state",
        },
        "redis": {"url": "redis://localhost:6379/0"},
    }
    base.update(overrides)
    return Config.model_validate(base)


@pytest.fixture
def world():
    log: list = []
    git = FakeGit(log)
    state = InMemoryStateStore(log)
    chunks = InMemoryChunkStore(log)
    artifacts = InMemoryArtifactStore(log)
    events = FakeEventQueue(log)

    def build(config: Config) -> Orchestrator:
        return Orchestrator(
            config=config,
            state=state,
            chunks=chunks,
            artifacts=artifacts,
            events=events,
            git_factory=lambda: git,
        )

    return log, git, state, chunks, artifacts, events, build


def seed_repo(git: FakeGit, branch: str, sha: str, files: dict[str, bytes]):
    git.branch_shas[branch] = sha
    git.trees[sha] = files
    git.known_commits.add(sha)


# -- initial index and no-op -------------------------------------------------


def test_initial_index_dispatches_eligible_files(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(
        git,
        "main",
        "sha1",
        {
            "src/a.py": b"x = 1",
            "src/notes.txt": b"hi",       # extension not allowed
            "docs/c.py": b"z = 3",        # out of scope
        },
    )
    report = build(make_config()).run()

    assert report.ok
    assert [e.source_path for e in events.events] == ["src/a.py"]
    event = events.events[0]
    assert event.event_type == "new_file" and event.stage == "chunk"
    assert event.repository_id == REPO and event.branch == "main"
    assert event.source_commit == "sha1"
    assert event.artifact_id in artifacts.artifacts
    assert state.states[(REPO, "main")].last_successful_commit == "sha1"
    assert state.committed[0]["applied_inventory"] == {
        "include_paths": ["src"],
        "exclude_paths": [],
    }


def test_second_run_with_no_changes_is_noop(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha1", {"src/a.py": b"x = 1"})
    state.seed(
        REPO, "main", last_successful_commit="sha1",
        applied_inventory={"include_paths": ["src"], "exclude_paths": []},
    )
    report = build(make_config()).run()

    assert report.ok
    assert report.branches[0].status == "noop"
    assert events.events == []
    assert not any(entry[0] == "diff" for entry in log)


# -- incremental changes -----------------------------------------------------


def seed_incremental(git, state):
    seed_repo(git, "main", "sha2", {"src/a.py": b"x = 2", "src/b.py": b"y = 1"})
    git.known_commits.add("sha1")
    state.seed(
        REPO, "main", last_successful_commit="sha1",
        applied_inventory={"include_paths": ["src"], "exclude_paths": []},
    )


def test_modified_file_deletes_chunks_before_publish(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_incremental(git, state)
    git.diff_results[("sha1", "sha2")] = [Change(ChangeKind.MODIFIED, "src/a.py")]
    chunks.chunks.add((REPO, "main", "src/a.py"))

    report = build(make_config()).run()

    assert report.ok
    assert [e.source_path for e in events.events] == ["src/a.py"]
    delete_idx = log.index(("delete", "src/a.py"))
    publish_idx = log.index(("publish", "src/a.py"))
    assert delete_idx < publish_idx
    assert state.states[(REPO, "main")].last_successful_commit == "sha2"


def test_deleted_file_purges_chunks_without_dispatch(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_incremental(git, state)
    git.diff_results[("sha1", "sha2")] = [Change(ChangeKind.DELETED, "src/a.py")]
    chunks.chunks.add((REPO, "main", "src/a.py"))

    report = build(make_config()).run()

    assert report.ok
    assert events.events == []
    assert ("delete", "src/a.py") in log
    assert (REPO, "main", "src/a.py") not in chunks.chunks
    assert state.states[(REPO, "main")].last_successful_commit == "sha2"


def test_rename_removes_old_path_and_indexes_new(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_incremental(git, state)
    git.diff_results[("sha1", "sha2")] = [
        Change(ChangeKind.DELETED, "src/a.py"),
        Change(ChangeKind.ADDED, "src/renamed.py"),
    ]
    git.trees["sha2"]["src/renamed.py"] = b"x = 2"

    report = build(make_config()).run()

    assert report.ok
    assert ("delete", "src/a.py") in log
    assert [e.source_path for e in events.events] == ["src/renamed.py"]


def test_changed_file_now_excluded_has_chunks_removed(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_incremental(git, state)
    git.diff_results[("sha1", "sha2")] = [Change(ChangeKind.MODIFIED, "tools/x.py")]
    git.trees["sha2"]["tools/x.py"] = b"t = 1"
    chunks.chunks.add((REPO, "main", "tools/x.py"))  # indexed under old inventory

    report = build(make_config()).run()

    assert report.ok
    assert (REPO, "main", "tools/x.py") not in chunks.chunks
    assert events.events == []


def test_binary_and_empty_files_are_skipped(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(
        git, "main", "sha1",
        {"src/bin.py": b"\x00\x01\x02", "src/empty.py": b"", "src/ok.py": b"a = 1"},
    )
    report = build(make_config()).run()

    assert report.ok
    assert [e.source_path for e in events.events] == ["src/ok.py"]
    assert report.branches[0].counts.skipped == 2


# -- inventory-removal purge ---------------------------------------------------


def test_removed_include_path_purged_before_git_comparison(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha2", {"src/a.py": b"x = 1"})
    git.known_commits.add("sha1")
    state.seed(
        REPO, "main", last_successful_commit="sha1",
        applied_inventory={"include_paths": ["src", "tools"], "exclude_paths": []},
    )
    chunks.chunks.add((REPO, "main", "tools/old.py"))

    report = build(make_config()).run()

    assert report.ok
    purge_idx = log.index(("purge", "tools", ()))
    fetch_idx = log.index(("fetch", "main"))
    assert purge_idx < fetch_idx  # purge strictly before Git comparison
    assert (REPO, "main", "tools/old.py") not in chunks.chunks
    assert state.committed[0]["applied_inventory"]["include_paths"] == ["src"]


def test_purge_failure_stops_branch_and_preserves_cursor(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha2", {"src/a.py": b"x = 1"})
    state.seed(
        REPO, "main", last_successful_commit="sha1",
        applied_inventory={"include_paths": ["src", "tools"], "exclude_paths": []},
    )
    chunks.fail_purge = RuntimeError("atlas unavailable")  # permanent failure

    report = build(make_config()).run()

    assert not report.ok
    assert not any(entry[0] == "diff" for entry in log)  # no Git comparison
    assert state.states[(REPO, "main")].last_successful_commit == "sha1"
    assert state.states[(REPO, "main")].applied_inventory["include_paths"] == [
        "src", "tools",
    ]


# -- failure and retry safety --------------------------------------------------


def test_publish_failure_does_not_advance_cursor(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha1", {"src/a.py": b"x = 1"})
    events.fail_publish = RuntimeError("redis down")  # permanent

    report = build(make_config()).run()

    assert not report.ok
    assert (REPO, "main") not in state.states or state.states[
        (REPO, "main")
    ].last_successful_commit is None
    assert state.failures, "failure must be recorded in run status"


def test_worker_failure_does_not_advance_cursor(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha1", {"src/a.py": b"x = 1"})
    state.worker_failures = ["src/a.py"]

    report = build(make_config()).run()

    assert not report.ok
    assert state.states[(REPO, "main")].last_successful_commit is None
    # Retry must be duplicate-free: the file's chunks were already deleted
    # before dispatch, so re-running is idempotent.
    assert ("delete", "src/a.py") in log


# -- force-push and reconciliation ----------------------------------------------


def test_force_push_uses_direct_tree_comparison(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha_new", {"src/a.py": b"x = 9"})
    git.known_commits.add("sha_old")  # unrelated history, still present
    state.seed(
        REPO, "main", last_successful_commit="sha_old",
        applied_inventory={"include_paths": ["src"], "exclude_paths": []},
    )
    git.diff_results[("sha_old", "sha_new")] = [
        Change(ChangeKind.MODIFIED, "src/a.py")
    ]

    report = build(make_config()).run()

    assert report.ok
    assert ("diff", "sha_old", "sha_new") in log  # direct comparison, no reindex
    assert [e.source_path for e in events.events] == ["src/a.py"]


def test_missing_prior_commit_triggers_full_reconciliation(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha2", {"src/a.py": b"x = 1", "src/new.py": b"n = 1"})
    # "sha_gone" is NOT in known_commits: the saved object is unavailable.
    state.seed(
        REPO, "main", last_successful_commit="sha_gone",
        applied_inventory={"include_paths": ["src"], "exclude_paths": []},
    )
    chunks.chunks.add((REPO, "main", "src/a.py"))
    chunks.chunks.add((REPO, "main", "src/stale.py"))  # gone from target tree

    report = build(make_config()).run()

    assert report.ok
    assert ("delete", "src/stale.py") in log  # drift removed
    assert sorted(e.source_path for e in events.events) == [
        "src/a.py",
        "src/new.py",
    ]
    assert state.states[(REPO, "main")].last_successful_commit == "sha2"


def test_diff_failure_falls_back_to_reconciliation(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha2", {"src/a.py": b"x = 1"})
    git.known_commits.add("sha1")
    state.seed(
        REPO, "main", last_successful_commit="sha1",
        applied_inventory={"include_paths": ["src"], "exclude_paths": []},
    )
    git.diff_errors[("sha1", "sha2")] = GitError("bad object", transient=False)

    report = build(make_config()).run()

    assert report.ok
    assert [e.source_path for e in events.events] == ["src/a.py"]


# -- leases and branch isolation ------------------------------------------------


def test_lease_conflict_prevents_overlapping_run(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha1", {"src/a.py": b"x = 1"})
    state.leases[(REPO, "main")] = "another-run"

    report = build(make_config()).run()

    assert not report.ok
    assert not any(entry[0] == "fetch" for entry in log)
    assert (REPO, "main") not in state.states  # state untouched


def test_branches_have_independent_cursors(world):
    log, git, state, chunks, artifacts, events, build = world
    seed_repo(git, "main", "sha-m", {"src/a.py": b"x = 1"})
    seed_repo(git, "release/2.x", "sha-r", {"src/a.py": b"x = 2"})
    config = make_config(
        inventory={
            "include_paths": ["src"],
            "branches": {"main": {}, "release/2.x": {}},
        }
    )
    report = build(config).run()

    assert report.ok
    assert state.states[(REPO, "main")].last_successful_commit == "sha-m"
    assert state.states[(REPO, "release/2.x")].last_successful_commit == "sha-r"
    by_branch = {e.branch: e.source_commit for e in events.events}
    assert by_branch == {"main": "sha-m", "release/2.x": "sha-r"}
