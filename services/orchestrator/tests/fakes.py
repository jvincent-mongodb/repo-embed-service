"""In-memory fakes for orchestrator tests.

Each fake appends to a shared ``log`` list so tests can assert cross-component
ordering (e.g. inventory purge before Git comparison, chunk delete before
event publish).
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from repo_embed_orchestrator.git import FileEntry
from repo_embed_orchestrator.paths import is_within
from repo_embed_orchestrator.stores import BranchState, WaitResult


class FakeGit:
    def __init__(self, log: list):
        self.log = log
        self.branch_shas: dict[str, str] = {}
        self.trees: dict[str, dict[str, bytes]] = {}
        self.known_commits: set[str] = set()
        self.diff_results: dict[tuple[str, str], list] = {}
        self.diff_errors: dict[tuple[str, str], Exception] = {}
        self.fetch_error: Exception | None = None

    def fetch_branch(self, branch: str) -> str:
        self.log.append(("fetch", branch))
        if self.fetch_error:
            raise self.fetch_error
        sha = self.branch_shas[branch]
        self.known_commits.add(sha)
        return sha

    def commit_exists(self, sha: str) -> bool:
        return sha in self.known_commits

    def list_files(self, sha: str) -> list[FileEntry]:
        self.log.append(("ls", sha))
        return [
            FileEntry(path=p, size=len(c))
            for p, c in sorted(self.trees[sha].items())
        ]

    def diff(self, old: str, new: str) -> list:
        self.log.append(("diff", old, new))
        if (old, new) in self.diff_errors:
            raise self.diff_errors[(old, new)]
        return list(self.diff_results.get((old, new), []))

    def read_file(self, sha: str, path: str) -> bytes:
        self.log.append(("read", sha, path))
        return self.trees[sha][path]


class InMemoryChunkStore:
    def __init__(self, log: list):
        self.log = log
        self.chunks: set[tuple[str, str, str]] = set()  # (repo, branch, path)
        self.fail_purge: Exception | None = None

    def delete_path(self, repository_id: str, branch: str, source_path: str) -> int:
        self.log.append(("delete", source_path))
        key = (repository_id, branch, source_path)
        existed = key in self.chunks
        self.chunks.discard(key)
        return 1 if existed else 0

    def purge_under(
        self, repository_id: str, branch: str, root: str, keep: tuple[str, ...] = ()
    ) -> int:
        self.log.append(("purge", root, keep))
        if self.fail_purge:
            raise self.fail_purge
        doomed = {
            key
            for key in self.chunks
            if key[0] == repository_id
            and key[1] == branch
            and is_within(key[2], root)
            and not any(is_within(key[2], k) for k in keep)
        }
        self.chunks -= doomed
        return len(doomed)

    def list_indexed_paths(self, repository_id: str, branch: str) -> set[str]:
        return {
            p for r, b, p in self.chunks if r == repository_id and b == branch
        }


class InMemoryArtifactStore:
    def __init__(self, log: list):
        self.log = log
        self.artifacts: dict[str, object] = {}
        self.fail_put: Exception | None = None

    def put_source_file(self, artifact) -> None:
        self.log.append(("put_artifact", artifact.source_path))
        if self.fail_put:
            raise self.fail_put
        self.artifacts[artifact.artifact_id] = artifact


class FakeEventQueue:
    def __init__(self, log: list):
        self.log = log
        self.events: list = []
        self.fail_publish: Exception | None = None

    def publish_new_file(self, event) -> None:
        self.log.append(("publish", event.source_path))
        if self.fail_publish:
            raise self.fail_publish
        self.events.append(event)


class InMemoryStateStore:
    def __init__(self, log: list | None = None):
        self.log = log if log is not None else []
        self.states: dict[tuple[str, str], BranchState] = {}
        self.leases: dict[tuple[str, str], str] = {}
        self.active_runs: dict[tuple[str, str], dict] = {}
        self.worker_failures: list[str] = []
        self.committed: list[dict] = []
        self.failures: list[dict] = []

    def seed(
        self,
        repository_id: str,
        branch: str,
        *,
        last_successful_commit: str | None = None,
        applied_inventory: dict | None = None,
    ) -> None:
        self.states[(repository_id, branch)] = BranchState(
            repository_id=repository_id,
            branch=branch,
            last_successful_commit=last_successful_commit,
            applied_inventory=applied_inventory,
            last_successful_run_at=datetime.now(timezone.utc),
            run_status="success",
        )

    def get_branch_state(self, repository_id: str, branch: str) -> BranchState | None:
        state = self.states.get((repository_id, branch))
        return copy.deepcopy(state) if state else None

    def acquire_lease(
        self, repository_id: str, branch: str, run_id: str, *, ttl_seconds: int
    ) -> bool:
        key = (repository_id, branch)
        if key in self.leases:
            return False
        self.leases[key] = run_id
        return True

    def release_lease(self, repository_id: str, branch: str, run_id: str) -> None:
        if self.leases.get((repository_id, branch)) == run_id:
            del self.leases[(repository_id, branch)]

    def begin_run(self, repository_id, branch, run_id, *, target_commit, counts):
        self.active_runs[(repository_id, branch)] = {
            "run_id": run_id,
            "target_commit": target_commit,
            "pending": 0,
        }
        self.log.append(("begin_run", branch, target_commit))

    def set_pending(self, repository_id, branch, run_id, pending):
        self.active_runs[(repository_id, branch)]["pending"] = pending

    def record_file_outcome(self, repository_id, branch, run_id, source_path, *, ok, error=None):
        pass

    def wait_for_completion(
        self, repository_id, branch, run_id, *, poll_seconds, timeout_seconds
    ) -> WaitResult:
        self.log.append(("wait", branch))
        if self.worker_failures:
            return WaitResult(completed=False, failed_files=list(self.worker_failures))
        return WaitResult(completed=True)

    def commit_success(self, repository_id, branch, run_id, *, commit, applied_inventory, counts):
        self.log.append(("commit", branch, commit))
        self.committed.append(
            {"branch": branch, "commit": commit, "applied_inventory": applied_inventory}
        )
        self.states[(repository_id, branch)] = BranchState(
            repository_id=repository_id,
            branch=branch,
            last_successful_commit=commit,
            applied_inventory=applied_inventory,
            last_successful_run_at=datetime.now(timezone.utc),
            run_status="success",
        )

    def record_failure(self, repository_id, branch, run_id, *, summary, counts):
        self.log.append(("fail", branch))
        self.failures.append({"branch": branch, "summary": summary})
        state = self.states.get((repository_id, branch))
        if state is None:
            state = BranchState(repository_id=repository_id, branch=branch)
            self.states[(repository_id, branch)] = state
        state.run_status = "failed"
