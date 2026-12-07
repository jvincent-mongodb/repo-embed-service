"""Versioned language registry (spec §7.1).

Maps a file extension to a language entry: the grammar module/package
(identifier and resolved version), and the syntax node types that become
structural sections (classes, functions, methods, declarations). Extension
detection is the documented initial mechanism and can be replaced without
touching the parser — callers go through ``for_path``.

Initial default registry (the open decision in spec §14): Python ships in the
base install; JavaScript, TypeScript, Go, Rust, and Java come from the
``grammars`` extra. Anything else — or a grammar whose package is not
installed — takes the documented fallback path (``unsupported`` / ``failed``
status, deterministic text splitting downstream in the chunker).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LanguageSpec:
    language: str
    extensions: tuple[str, ...]
    grammar_module: str  # importable module exposing the grammar
    grammar_package: str  # pip package, for version reporting
    section_types: dict[str, str]  # syntax node type -> section kind
    grammar_attr: str = "language"  # module attribute returning the grammar


_JS_SECTION_TYPES = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "method_definition": "method",
}

DEFAULT_LANGUAGES: tuple[LanguageSpec, ...] = (
    LanguageSpec(
        language="python",
        extensions=(".py", ".pyi"),
        grammar_module="tree_sitter_python",
        grammar_package="tree-sitter-python",
        section_types={
            "function_definition": "function",
            "class_definition": "class",
        },
    ),
    LanguageSpec(
        language="javascript",
        extensions=(".js", ".jsx"),
        grammar_module="tree_sitter_javascript",
        grammar_package="tree-sitter-javascript",
        section_types=dict(_JS_SECTION_TYPES),
    ),
    LanguageSpec(
        language="typescript",
        extensions=(".ts", ".tsx"),
        grammar_module="tree_sitter_typescript",
        grammar_package="tree-sitter-typescript",
        grammar_attr="language_typescript",
        section_types={
            **_JS_SECTION_TYPES,
            "abstract_class_declaration": "class",
            "interface_declaration": "interface",
        },
    ),
    LanguageSpec(
        language="go",
        extensions=(".go",),
        grammar_module="tree_sitter_go",
        grammar_package="tree-sitter-go",
        section_types={
            "function_declaration": "function",
            "method_declaration": "method",
            "type_declaration": "type",
        },
    ),
    LanguageSpec(
        language="rust",
        extensions=(".rs",),
        grammar_module="tree_sitter_rust",
        grammar_package="tree-sitter-rust",
        section_types={
            "function_item": "function",
            "impl_item": "impl",
            "struct_item": "struct",
            "trait_item": "trait",
            "mod_item": "module",
        },
    ),
    LanguageSpec(
        language="java",
        extensions=(".java",),
        grammar_module="tree_sitter_java",
        grammar_package="tree-sitter-java",
        section_types={
            "class_declaration": "class",
            "interface_declaration": "interface",
            "enum_declaration": "enum",
            "method_declaration": "method",
            "constructor_declaration": "constructor",
        },
    ),
)


@dataclass
class LanguageRegistry:
    specs: tuple[LanguageSpec, ...] = field(default=DEFAULT_LANGUAGES)

    def __post_init__(self) -> None:
        self._by_extension: dict[str, LanguageSpec] = {}
        for spec in self.specs:
            for extension in spec.extensions:
                self._by_extension[extension.lower()] = spec

    def for_path(self, path: str) -> LanguageSpec | None:
        name = path.rsplit("/", 1)[-1]
        if "." not in name:
            return None
        extension = "." + name.rsplit(".", 1)[-1]
        return self._by_extension.get(extension.lower())

    @property
    def supported_extensions(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_extension))

    @property
    def languages(self) -> tuple[str, ...]:
        return tuple(spec.language for spec in self.specs)
