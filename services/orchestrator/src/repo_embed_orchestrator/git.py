"""Git repository access — the repository adapter folded into the
orchestrator (spec §3.2, §4, §6).

Uses Git tree comparisons only: never filesystem modification times, never
first-parent/merge-base assumptions. Rename detection is disabled, so a
rename surfaces as a deletion of the old path plus an addition of the new
path (the spec's default handling, §6.2).

Credentials arrive via the clone URL or the process environment (e.g.
GIT_ASKPASS); prefer short-lived credentials or a mounted secret. Credential-
bearing URLs are redacted from all error messages.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .changes import Change, parse_name_status_z

_TRANSIENT_HINTS = (
    "timed out",
    "timeout",
    "connection",
    "temporarily unavailable",
    "reset by peer",
    "early eof",
    "tls handshake",
    "could not resolve host",
    "network is unreachable",
)

_USERINFO_RE = re.compile(r"://[^/@\s]+@")


def redact_url(url: str) -> str:
    return _USERINFO_RE.sub("://***@", url)


class GitError(Exception):
    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int


class GitAdapter:
    """A local bare mirror of the target repository, refreshed per run."""

    def __init__(self, url: str, mirror_dir: str | Path, *, env: dict | None = None):
        self._url = url
        self._dir = Path(mirror_dir)
        self._env = env  # e.g. GIT_ASKPASS / GIT_SSH_COMMAND; never logged

    def _run(self, args: list[str]) -> bytes:
        env = {**os.environ, **(self._env or {})}
        try:
            proc = subprocess.run(
                ["git", *args], capture_output=True, timeout=600, env=env
            )
        except subprocess.TimeoutExpired as exc:
            raise GitError(f"git {args[0]} timed out", transient=True) from exc
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", "replace").strip()
            message = f"git {args[0]} failed: {stderr[:300]}".replace(
                self._url, redact_url(self._url)
            )
            transient = any(hint in stderr.lower() for hint in _TRANSIENT_HINTS)
            raise GitError(message, transient=transient)
        return proc.stdout

    def _git(self, args: list[str]) -> bytes:
        return self._run(["-C", str(self._dir), *args])

    def ensure_mirror(self) -> None:
        if (self._dir / "HEAD").exists():
            return
        self._dir.parent.mkdir(parents=True, exist_ok=True)
        self._run(["clone", "--bare", "--", self._url, str(self._dir)])

    def fetch_branch(self, branch: str) -> str:
        """Fetch the branch and resolve its target commit SHA."""
        self.ensure_mirror()
        self._git(
            [
                "fetch",
                "--no-tags",
                "origin",
                f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
            ]
        )
        return self._git(["rev-parse", f"refs/remotes/origin/{branch}"]).decode().strip()

    def commit_exists(self, sha: str) -> bool:
        try:
            self._git(["cat-file", "-e", f"{sha}^{{commit}}"])
            return True
        except GitError as exc:
            if exc.transient:
                raise
            return False

    def list_files(self, sha: str) -> list[FileEntry]:
        """All tracked files (path and blob size) at the given commit."""
        out = self._git(["ls-tree", "-r", "-z", "--long", sha])
        entries: list[FileEntry] = []
        for record in out.decode("utf-8").split("\0"):
            if not record:
                continue
            meta, path = record.split("\t", 1)
            parts = meta.split()
            size = int(parts[3]) if len(parts) > 3 and parts[3] != "-" else 0
            entries.append(FileEntry(path=path, size=size))
        return entries

    def diff(self, old: str, new: str) -> list[Change]:
        """Complete changed-path set between two commits: additions,
        modifications, and deletions. Renames are not detected (old path
        deleted + new path added)."""
        out = self._git(
            ["diff-tree", "-r", "--no-renames", "--name-status", "-z", old, new]
        )
        return parse_name_status_z(out)

    def read_file(self, sha: str, path: str) -> bytes:
        return self._git(["show", f"{sha}:{path}"])
