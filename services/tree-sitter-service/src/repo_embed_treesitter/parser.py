"""Grammar loading and structural section extraction (spec §7.1).

A fresh ``tree_sitter.Parser`` is created per parse call, so parsing is
thread-safe by construction inside the bounded executor (runner.py); the
grammar ``Language`` objects are cached. Outcomes are reported, never raised:
``unsupported`` for extensions outside the registry, ``failed`` for missing
grammars or parse errors, ``ok`` otherwise — the chunker applies the
documented deterministic fallback to non-``ok`` outcomes (spec §7.2).

Line ranges are 1-based and inclusive, matching the chunker's contract.
Decorated definitions (e.g. Python ``@decorator``) are transparent: the inner
definition's own range is reported, excluding the decorator lines.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import logging
from dataclasses import dataclass, field

from tree_sitter import Language, Parser

from .registry import LanguageRegistry, LanguageSpec

log = logging.getLogger("repo_embed_treesitter.parser")


@dataclass(frozen=True)
class Section:
    """A structural code section. Line numbers are 1-based and inclusive."""

    kind: str
    start_line: int
    end_line: int
    name: str | None = None
    children: tuple["Section", ...] = ()

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "name": self.name,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class ParseOutcome:
    status: str  # ok | unsupported | failed
    language: str | None = None
    grammar_version: str | None = None
    parser_version: str | None = None
    sections: tuple[Section, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "language": self.language,
            "grammar_version": self.grammar_version,
            "parser_version": self.parser_version,
            "sections": [section.to_dict() for section in self.sections],
            "error": self.error,
        }


class GrammarUnavailableError(Exception):
    pass


def _section_name(node) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    return name_node.text.decode("utf-8", errors="replace")


def _collect(node, section_types: dict[str, str]) -> tuple[Section, ...]:
    sections: list[Section] = []
    for child in node.named_children:
        kind = section_types.get(child.type)
        if kind is not None:
            sections.append(
                Section(
                    kind=kind,
                    name=_section_name(child),
                    start_line=child.start_point.row + 1,
                    end_line=child.end_point.row + 1,
                    children=_collect(child, section_types),
                )
            )
        else:
            sections.extend(_collect(child, section_types))
    return tuple(sections)


class TreeSitterParser:
    def __init__(self, registry: LanguageRegistry | None = None):
        self._registry = registry or LanguageRegistry()
        self._languages: dict[str, tuple[object, str]] = {}
        self.parser_version = importlib.metadata.version("tree-sitter")

    @property
    def registry(self) -> LanguageRegistry:
        return self._registry

    def load_all(self) -> dict[str, str]:
        """Eagerly load every registry grammar. Returns {language: error} for
        those that failed — used at startup so a deployment with no usable
        grammar fails fast rather than failing every parse."""
        errors: dict[str, str] = {}
        for spec in self._registry.specs:
            try:
                self._language(spec)
            except GrammarUnavailableError as exc:
                log.error("grammar_unavailable", extra={"language": spec.language})
                errors[spec.language] = str(exc)
        return errors

    def parse(self, *, path: str, content: str) -> ParseOutcome:
        spec = self._registry.for_path(path)
        if spec is None:
            return ParseOutcome(status="unsupported")
        try:
            language, grammar_version = self._language(spec)
        except GrammarUnavailableError as exc:
            return ParseOutcome(status="failed", language=spec.language, error=str(exc))
        try:
            tree = Parser(language).parse(content.encode("utf-8", errors="replace"))
            sections = _collect(tree.root_node, spec.section_types)
        except Exception as exc:
            return ParseOutcome(
                status="failed",
                language=spec.language,
                grammar_version=grammar_version,
                parser_version=self.parser_version,
                error=(str(exc) or type(exc).__name__)[:300],
            )
        return ParseOutcome(
            status="ok",
            language=spec.language,
            grammar_version=grammar_version,
            parser_version=self.parser_version,
            sections=sections,
        )

    def _language(self, spec: LanguageSpec) -> tuple[object, str]:
        if spec.language not in self._languages:
            try:
                module = importlib.import_module(spec.grammar_module)
            except ImportError as exc:
                raise GrammarUnavailableError(
                    f"grammar for {spec.language} is not installed "
                    f"(pip install {spec.grammar_package})"
                ) from exc
            language = Language(getattr(module, spec.grammar_attr)())
            try:
                version = importlib.metadata.version(spec.grammar_package)
            except importlib.metadata.PackageNotFoundError:
                version = "unknown"
            self._languages[spec.language] = (language, version)
        return self._languages[spec.language]
