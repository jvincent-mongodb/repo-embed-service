"""Command-line entry point for the embedding service (spec §4, §8).

    repo-embed-embedding --config indexing.yaml

The model is loaded once here, before the server accepts traffic; a model
initialization failure exits non-zero (fail fast, spec §5/§8). Native CPU
thread limits are applied before the inference runtime is imported so they
fit the instance allocation.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

import yaml
from pydantic import ValidationError

from .config import load_config
from .model import InferenceError, SentenceTransformerBackend
from .runner import InferenceRunner
from .service import create_app

log = logging.getLogger("repo_embed_embedding.cli")


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo-embed-embedding",
        description="Serve the local embedding model over /v1/embed.",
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

    if config.embedding.cpu_threads:
        # Must be set before the native runtime initializes its thread pools.
        os.environ.setdefault("OMP_NUM_THREADS", str(config.embedding.cpu_threads))

    backend = SentenceTransformerBackend(
        config.embedding.model,
        device=config.embedding.device,
        cpu_threads=config.embedding.cpu_threads,
        prompt_name=config.embedding.prompt_name,
    )
    try:
        backend.load()
    except InferenceError as exc:
        log.error("model_init_failed", extra={"error": str(exc)[:500]})
        return 1
    log.info(
        "model_loaded",
        extra={
            "model": backend.model_id,
            "dimensions": backend.dimensions,
            "device": config.embedding.device,
            "prompt_name": backend.prompt_name,
        },
    )

    runner = InferenceRunner(
        backend,
        max_concurrent=config.embedding.max_concurrent_inference_per_instance,
        max_batch=config.max_batch,
    )
    app = create_app(runner)

    import uvicorn

    # uvicorn installs its own SIGINT/SIGTERM handling for clean shutdown.
    uvicorn.Server(
        uvicorn.Config(
            app,
            host=config.service.host,
            port=config.service.port,
            log_level=args.log_level.lower(),
        )
    ).run()
    runner.shutdown()
    log.info("embedding_service_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
