"""Command-line entry point for the text parsing service.

    repo-embed-textparse --config indexing.yaml

Unlike the Tree-sitter service there are no external grammars to load, so
startup is unconditional; config validation is still fail-fast.
"""
from __future__ import annotations

import argparse
import logging
import sys

import yaml
from pydantic import ValidationError

from .config import load_config
from .parser import TextParser
from .runner import ParseRunner
from .service import create_app

log = logging.getLogger("repo_embed_textparse.cli")


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo-embed-textparse",
        description="Serve structural prose parsing over /v1/parse.",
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

    parser_impl = TextParser()
    runner = ParseRunner(
        parser_impl, max_concurrent=config.parser.max_concurrent_per_instance
    )
    app = create_app(runner, parser_impl)
    log.info(
        "text_parser_starting",
        extra={"extensions": list(parser_impl.supported_extensions)},
    )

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
    log.info("text_parser_service_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
