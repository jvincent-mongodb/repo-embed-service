"""Language registry tests (spec §7.1).

Cover: extension lookup (case-insensitive, path-aware), unsupported
extensions, and registry entry well-formedness.
"""
from __future__ import annotations

from repo_embed_treesitter.registry import DEFAULT_LANGUAGES, LanguageRegistry


def test_lookup_by_extension():
    registry = LanguageRegistry()

    assert registry.for_path("src/main.py").language == "python"
    assert registry.for_path("a/b/c.go").language == "go"
    assert registry.for_path("Component.tsx").language == "typescript"


def test_lookup_is_case_insensitive():
    registry = LanguageRegistry()

    assert registry.for_path("Module.PY").language == "python"


def test_unsupported_extensions_return_none():
    registry = LanguageRegistry()

    assert registry.for_path("README.md") is None
    assert registry.for_path("Makefile") is None
    assert registry.for_path("src/.gitignore") is None


def test_every_entry_is_well_formed():
    for spec in DEFAULT_LANGUAGES:
        assert spec.language
        assert spec.extensions
        assert all(ext.startswith(".") for ext in spec.extensions)
        assert spec.grammar_module
        assert spec.grammar_package
        assert spec.section_types
        assert all(isinstance(kind, str) for kind in spec.section_types.values())


def test_supported_extensions_are_sorted_and_unique():
    registry = LanguageRegistry()
    extensions = registry.supported_extensions

    assert list(extensions) == sorted(set(extensions))
    assert ".py" in extensions
