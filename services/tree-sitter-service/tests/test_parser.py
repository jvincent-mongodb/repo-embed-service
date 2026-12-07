"""Parser tests against the real Python grammar (spec §7.1, §12).

Cover: structural sections with hierarchy and 1-based inclusive line ranges,
name context, version metadata, unsupported extensions, missing grammars,
and error-tolerant parsing of broken source.
"""
from __future__ import annotations

import pytest

pytest.importorskip("tree_sitter_python")

from repo_embed_treesitter.parser import TreeSitterParser
from repo_embed_treesitter.registry import LanguageRegistry, LanguageSpec

SOURCE = """\
import os


class Foo:
    def method(self):
        def inner():
            return 1
        return inner


def top():
    pass
"""


@pytest.fixture
def parser():
    return TreeSitterParser()


def test_python_sections_with_hierarchy_and_ranges(parser):
    outcome = parser.parse(path="src/foo.py", content=SOURCE)

    assert outcome.status == "ok"
    assert outcome.language == "python"
    assert outcome.error is None

    foo, top = outcome.sections
    assert (foo.kind, foo.name) == ("class", "Foo")
    assert (foo.start_line, foo.end_line) == (4, 8)
    assert (top.kind, top.name) == ("function", "top")
    assert (top.start_line, top.end_line) == (11, 12)

    (method,) = foo.children
    assert (method.kind, method.name) == ("function", "method")
    assert (method.start_line, method.end_line) == (5, 8)
    (inner,) = method.children
    assert (inner.kind, inner.name) == ("function", "inner")
    assert (inner.start_line, inner.end_line) == (6, 7)


def test_version_metadata_is_reported(parser):
    outcome = parser.parse(path="a.py", content="x = 1\n")

    assert outcome.grammar_version  # resolved from the installed package
    assert outcome.parser_version  # tree-sitter runtime version


def test_unsupported_extension(parser):
    outcome = parser.parse(path="README.md", content="# hi\n")

    assert outcome.status == "unsupported"
    assert outcome.language is None
    assert outcome.sections == ()


def test_missing_grammar_reports_failed():
    spec = LanguageSpec(
        language="cobol",
        extensions=(".cbl",),
        grammar_module="tree_sitter_cobol",
        grammar_package="tree-sitter-cobol",
        section_types={"x": "y"},
    )
    parser = TreeSitterParser(LanguageRegistry(specs=(spec,)))

    outcome = parser.parse(path="prog.cbl", content="DISPLAY 1.\n")

    assert outcome.status == "failed"
    assert outcome.language == "cobol"
    assert "not installed" in outcome.error


def test_broken_source_still_yields_sections(parser):
    # Tree-sitter is error-tolerant: a syntax error does not fail the parse,
    # and intact declarations are still reported.
    outcome = parser.parse(
        path="broken.py", content="def ok():\n    pass\n\ndef broken(:\n"
    )

    assert outcome.status == "ok"
    assert any(section.name == "ok" for section in outcome.sections)


def test_decorated_definition_is_transparent(parser):
    outcome = parser.parse(
        path="d.py", content="@decorator\ndef wrapped():\n    pass\n"
    )

    assert outcome.status == "ok"
    (section,) = outcome.sections
    assert (section.kind, section.name) == ("function", "wrapped")
    # The inner definition's own range excludes the decorator lines
    # (documented registry behavior).
    assert section.start_line == 2


def test_outcome_serializes_to_the_chunker_contract(parser):
    outcome = parser.parse(path="src/foo.py", content=SOURCE)
    data = outcome.to_dict()

    assert set(data) == {
        "status", "language", "grammar_version", "parser_version", "sections", "error",
    }
    section = data["sections"][0]
    assert set(section) == {"kind", "name", "start_line", "end_line", "children"}
