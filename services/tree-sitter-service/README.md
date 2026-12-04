# Tree-sitter Parsing Service

Internal FastAPI service that parses source files into structural sections (spec §3.3,
§7.1).

Responsibilities:

- Select a grammar through a versioned language registry keyed on file extension;
  the registry defines supported extensions, grammar identifiers/versions, and
  fallback behavior.
- Parse supported source files and return structural code sections (classes,
  functions, methods, declarations, nested scopes) with source byte/line ranges,
  language/grammar metadata, and hierarchy/name context.
- Return a documented deterministic fallback outcome for unsupported extensions or
  parse failures, and report the parser outcome.
- Run CPU-bound parsing under bounded execution (bounded worker/executor capacity) —
  never blocking the FastAPI event loop.

Chunk sizing, overlap, and other post-processing live in the chunker worker, not here,
so retrieval policies can evolve without changing this service.
