"""Command-line entry point for the Tree-sitter parsing service (spec §4, §7.1).

    repo-embed-treesitter --config indexing.yaml

Every registry grammar is loaded before the server accepts traffic; a grammar
whose package is missing is logged and will report ``failed`` per parse, but
a deployment where no grammar loads at all exits non-zero (fail fast).
"""
from __future__ import annotations

import argparse
import logging
import sys

import yaml
from pydantic import ValidationError

from .config import load_config
from .parser import TreeSitterParser
from .runner import ParseRunner
from .service import create_app

log = logging.getLogger("repo_embed_treesitter.cli")


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo-embed-treesitter",
        description="Serve structural source-file parsing over /v1/parse.",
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

    parser_impl = TreeSitterParser()
    errors = parser_impl.load_all()
    available = [
        spec.language for spec in parser_impl.registry.specs if spec.language not in errors
    ]
    if not available:
        log.error("no_grammars_available", extra={"errors": errors})
        return 1
    log.info(
        "grammars_loaded",
        extra={"available": available, "unavailable": sorted(errors)},
    )

    runner = ParseRunner(
        parser_impl, max_concurrent=config.parser.max_concurrent_per_instance
    )
    app = create_app(runner, parser_impl)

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
    log.info("tree_sitter_service_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
