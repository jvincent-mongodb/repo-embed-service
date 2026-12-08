"""Command-line entry point for the run orchestrator (spec §4).

    repo-embed-orchestrator --config indexing.yaml [--work-dir DIR]

Exit codes: 0 = all branches succeeded (including no-op runs), 1 = required
work failed or state could not be committed, 2 = configuration invalid.

Secrets are injected at runtime: ``atlas.uri`` and ``redis.url`` may be given
as ``env:VAR_NAME`` references so no credential is written to configuration
or logs (spec §10).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

import yaml
from pydantic import ValidationError

from .config import Config, load_config, redacted_dump
from .git import GitAdapter
from .logging_config import configure_logging
from .mongo import MongoArtifactStore, MongoChunkStore, MongoStateStore
from .orchestrator import Orchestrator
from .redis_queue import RedisListEventQueue

log = logging.getLogger("repo_embed_orchestrator.cli")


def _resolve_secret(value: str) -> str:
    if value.startswith("env:"):
        var = value[4:]
        try:
            return os.environ[var]
        except KeyError:
            raise SystemExit(f"environment variable {var} is not set")
    return value


def build_orchestrator(config: Config, *, work_dir: Path) -> Orchestrator:
    import pymongo

    client = pymongo.MongoClient(_resolve_secret(config.atlas.uri))
    db = client[config.atlas.database]

    state = MongoStateStore(db[config.atlas.state_collection])
    chunks = MongoChunkStore(db[config.atlas.chunk_collection])
    artifacts = MongoArtifactStore(db[config.pipeline.artifact_collection])
    for store in (state, chunks, artifacts):
        store.ensure_indexes()  # index definitions validated at startup (§9.3)

    events = RedisListEventQueue(
        _resolve_secret(config.redis.url), queue=config.redis.new_file_queue
    )
    mirror = work_dir / "repo.git"
    return Orchestrator(
        config=config,
        state=state,
        chunks=chunks,
        artifacts=artifacts,
        events=events,
        # env: reference resolves here, so a credential-bearing clone URL can
        # live in the mounted secret instead of the config file (spec §10).
        git_factory=lambda: GitAdapter(_resolve_secret(config.repository_url), mirror),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo-embed-orchestrator",
        description="Run one indexing pass over the configured inventory.",
    )
    parser.add_argument("--config", required=True, help="path to the indexing config YAML")
    parser.add_argument(
        "--work-dir",
        default=None,
        help="directory for the local Git mirror (default: a fresh temp dir per run)",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    configure_logging(args.log_level)

    try:
        config = load_config(args.config)
    except (ValidationError, ValueError, yaml.YAMLError, OSError) as exc:
        log.error("config_invalid", extra={"error": str(exc)[:500]})
        return 2

    # Effective configuration is logged with secrets redacted (§5).
    log.info("config_loaded", extra={"config": redacted_dump(config)})

    work_dir = Path(args.work_dir) if args.work_dir else Path(
        tempfile.mkdtemp(prefix="repo-embed-")
    )

    try:
        orchestrator = build_orchestrator(config, work_dir=work_dir)
    except Exception as exc:
        log.exception("startup_failed", extra={"error": str(exc)[:500]})
        return 1

    report = orchestrator.run()
    for branch in report.branches:
        log.info(
            "branch_outcome",
            extra={
                "run_id": report.run_id,
                "branch": branch.branch,
                "status": branch.status,
                "detail": branch.detail,
                **branch.counts.to_dict(),
            },
        )
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
