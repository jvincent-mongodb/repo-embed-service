# Tree-sitter Parsing Service

Internal FastAPI service that parses source files into structural sections (spec §3.3,
§7.1).

## Usage

```bash
pip install -e 'services/tree-sitter-service[grammars]'
repo-embed-treesitter --config indexing.yaml
```

Reads the same versioned config file as the orchestrator, validating only the
sections this stage needs (`parser`, `service`). `service.host`/`port` set the
listen address (`services.tree_sitter_url` is how the chunker reaches it), and
`parser.max_concurrent_per_instance` bounds concurrent parses per instance.

The base install ships the Python grammar; the `grammars` extra adds
JavaScript, TypeScript, Go, Rust, and Java. At startup every registry grammar
is loaded; missing ones are logged and report `failed` per parse, and if none
load the service exits non-zero.

Endpoints:

- `POST /v1/parse` — `{"path", "content"}` → `{"status", "language",
  "grammar_version", "parser_version", "sections", "error"}`. Per-file
  outcomes are always 200: `ok`, `unsupported` (extension outside the
  registry), or `failed` (grammar missing/parse error) — the chunker applies
  the documented deterministic fallback to non-`ok` outcomes. Sections carry
  `kind`, `name`, 1-based inclusive `start_line`/`end_line`, and nested
  `children`.
- `GET /v1/health` — supported extensions, languages, parser version, limits.

## Layout

```
src/repo_embed_treesitter/
├── cli.py       # entry point; loads all registry grammars, fail fast if none
├── service.py   # FastAPI app factory: /v1/parse + /v1/health
├── runner.py    # bounded parse executor (CPU off the event loop)
├── parser.py    # grammar loading, section extraction, outcome contract
├── registry.py  # extension → language/grammar registry with section node types
└── config.py    # this stage's view of the shared config file
```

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
