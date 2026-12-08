# Text Parsing Service

Internal FastAPI service that parses prose documents into structural sections
— the prose sibling of the Tree-sitter service, built for docs repositories
(Markdown/MDX, reStructuredText, plain text). It speaks the exact same
`/v1/parse` contract, so the chunker worker uses one client for both and its
logical-section chunking applies unchanged.

## Usage

```bash
pip install -e services/text-parser-service
repo-embed-textparse --config indexing.yaml
```

Reads the same versioned config file as the other services, validating only
`parser` (`max_concurrent_per_instance`) and `service` (`host`/`port`).

Endpoints:

- `POST /v1/parse` — `{"path", "content"}` → `{"status", "language",
  "grammar_version", "parser_version", "sections", "error"}`. Per-file
  outcomes are always 200: `ok`, `unsupported` (extension outside the
  registry), or `failed`. `language` is `markdown` | `rst` | `text`;
  `grammar_version` is always null (prose formats are unversioned).
  `.txt` is parsed as RST first (Snooty convention — docs systems keep
  reStructuredText in `.txt` files); structureless text falls back to flat
  paragraph blocks.
- `GET /v1/health` — supported extensions, formats, parser version, limits.

## Layout

```
src/repo_embed_textparse/
├── cli.py       # entry point
├── service.py   # FastAPI app factory: /v1/parse + /v1/health
├── runner.py    # bounded parse executor (CPU off the event loop)
├── parser.py    # format dispatch + outcome contract
├── registry.py  # extension → format registry (.md/.markdown/.mdx/.rst/.txt)
├── markdown.py  # ATX/setext headings, fence + frontmatter protection
├── rst.py       # underline/overline headings, docutils-style levels
├── text.py      # flat paragraph blocks (deterministic .txt behavior)
└── sections.py  # section tree model, subtree ranges, paragraph leaves
```

## Chunking best practices implemented

- **Structure first**: heading hierarchy becomes the section tree; a section
  spans its whole subtree, so the chunker preserves a complete topic as one
  chunk by default (no size target unless `chunking.max_tokens` is set).
- **Paragraph-granular leaves**: blank-line-separated blocks are emitted as
  leaf children, so when a size target *is* set, oversized sections split at
  paragraph boundaries instead of blind line windows.
- **Protected regions**: fenced code blocks and YAML frontmatter in Markdown,
  literal blocks and directive bodies in RST (via the column-0 rule) never
  produce phantom sections; heading-shaped lines inside them stay content.
- **docutils-faithful RST levels**: each adornment style (character +
  overline flag) gets its level by order of first appearance.
- **CommonMark details**: closing ATX hashes require a preceding space
  (`# C#` keeps its name), `#nospace` is not a heading, fences may carry info
  strings, unclosed fences run to end of document.
- **Never split mid-line**: all ranges are 1-based inclusive whole lines;
  content outside sections (frontmatter, pre-heading preamble) is preserved
  as chunker gap chunks — nothing is silently dropped.
- **Deterministic fallback preserved**: unsupported extensions return
  `unsupported` so the chunker's text-fallback splitter handles them.

Note: the orchestrator's default `include_extensions` list contains no prose
extensions — add `.md`/`.rst`/`.txt`/`.mdx` there (via `config.` values) for
docs repos, and set `services.text_parser_url` (the Helm chart injects it
automatically when the text parser component is enabled).
