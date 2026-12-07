"""Command-line entry point for an embedding worker (spec §4).

    repo-embed-embedder --config indexing.yaml

Deploy N replicas for the worker pool (``embedding.worker_replicas``); each
process pops one event at a time and its consume-embed-write cycle is binding
until completion, so pool size bounds worker-side request concurrency (spec
§8).
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

import yaml
from pydantic import ValidationError

from .config import load_config
from .worker import EmbedderWorker

log = logging.getLogger("repo_embed_embedder.cli")


def _resolve_secret(value: str) -> str:
    if value.startswith("env:"):
        var = value[4:]
        try:
            return os.environ[var]
        except KeyError:
            raise SystemExit(f"environment variable {var} is not set")
    return value


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo-embed-embedder",
        description="Consume new_chunk events, embed via the embedding service, write chunks to Atlas.",
    )
    parser.add_argument("--config", required=True, help="path to the indexing config YAML")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    _configure_logging(args.log_level)

    try:
        config = load_config(args.config)
    except (ValidationError, ValueError, yaml.YAMLError, OSError) as exc:
        log.error("config_invalid", extra={"error": str(exc)[:500]})
        return 2

    import pymongo

    from .artifacts import MongoArtifactStore
    from .embed_client import EmbeddingClient
    from .queue import RedisListQueue
    from .state import MongoStateReporter
    from .writer import MongoChunkWriter

    db = pymongo.MongoClient(_resolve_secret(config.atlas.uri))[config.atlas.database]
    worker = EmbedderWorker(
        config=config,
        queue=RedisListQueue(_resolve_secret(config.redis.url)),
        store=MongoArtifactStore(db[config.pipeline.artifact_collection]),
        embedder=EmbeddingClient(config.services.embedding_url),
        writer=MongoChunkWriter(db[config.atlas.chunk_collection]),
        state=MongoStateReporter(db[config.atlas.state_collection]),
    )

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    worker.run_forever(stop)
    log.info("embedder_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
