"""Parser routing tests: prose extensions go to the text parser service,
everything else to Tree-sitter, case-insensitively."""
from __future__ import annotations

import pytest

from repo_embed_chunker.routing import DEFAULT_PROSE_EXTENSIONS, ParserRouter


class StubParser:
    def __init__(self, name):
        self.name = name
        self.calls: list[str] = []

    def parse(self, *, path, content):
        self.calls.append(path)
        return self.name


@pytest.fixture
def pair():
    return StubParser("code"), StubParser("prose")


@pytest.mark.parametrize("path", ["docs/a.md", "docs/a.MD", "b.markdown", "c.mdx",
                                  "d.rst", "e.txt"])
def test_prose_extensions_route_to_text_parser(pair, path):
    code, prose = pair
    router = ParserRouter(code, prose)

    assert router.parse(path=path, content="x") == "prose"
    assert prose.calls == [path]
    assert code.calls == []


@pytest.mark.parametrize("path", ["src/a.py", "b.go", "c.js", "Makefile", "d.yaml"])
def test_code_extensions_route_to_tree_sitter(pair, path):
    code, prose = pair
    router = ParserRouter(code, prose)

    assert router.parse(path=path, content="x") == "code"
    assert code.calls == [path]
    assert prose.calls == []


def test_routing_table_mirrors_text_parser_registry():
    from repo_embed_textparse.registry import supported_extensions

    assert set(DEFAULT_PROSE_EXTENSIONS) == set(supported_extensions())
