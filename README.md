# Repository Chunking and Embedding Service

A modular Python service that indexes configured Git repository branches/paths into
MongoDB Atlas for semantic retrieval by coding agents. Source files are parsed with
Tree-sitter into logical chunks, embedded locally with Voyage-4-nano, and stored with
full source metadata. Incremental runs refresh only changed or deleted files.

Development spec: [Repository Chunking and Embedding Service — Development Specification](https://docs.google.com/document/d/1dEGuNk9VT_rct89N-KsQucUBvfvT_w3KmBoq_iVTy5I/edit?tab=t.0)

## Architecture

![Pipeline architecture](docs/architecture.png)

A scheduled run produces UUID-backed per-file artifacts; Redis carries `new_file` and
`new_chunk` events between worker pools; an intermediate data store holds file/chunk
artifacts; chunk and run-state records persist in MongoDB Atlas. Stages communicate
through versioned interfaces and artifact contracts so the MVP can run in one process
while supporting separation into independent services and worker pools later.

## Services

| Directory | Role |
| --- | --- |
| `services/launcher` | Long-lived launcher submitting a distinct, isolated Kubernetes Job per run (CronJob acceptable for MVP). Applies concurrency and duplicate-run controls; preserves per-run manifest, logs, and outcome. |
| `services/orchestrator` | Run orchestrator (includes the repository adapter): creates run IDs, loads/validates inventory, performs inventory-removal purges before Git comparison, authenticates to Git with read-only credentials and resolves configured branches, computes the changed-path set via tree diffs, deletes stale Atlas chunks, dispatches replacement work, and advances branch cursors only after required work succeeds. |
| `services/tree-sitter-service` | Internal FastAPI parsing service. Maps file extensions to versioned Tree-sitter grammars via a language registry, returns structural sections with source ranges and hierarchy metadata. CPU-bound parsing runs under bounded execution, off the event loop. |
| `services/text-parser-service` | Internal FastAPI parsing service for prose documents (Markdown/MDX, reStructuredText, plain text) — the docs-repo sibling of the Tree-sitter service, speaking the same `/v1/parse` contract. Heading-hierarchy sections with paragraph-granular leaves; fenced code and literal blocks are protected regions. The chunker routes prose extensions here when `services.text_parser_url` is configured. |
| `services/chunker-worker` | Worker pool consuming `new_file` events. Retrieves source artifacts by UUID, calls the Tree-sitter service, applies logical-section chunking plus configured size/overlap policies, stores chunk artifacts, and publishes `new_chunk` events. Reconciles its own orphaned source-file artifacts. |
| `services/embedding-service` | Internal FastAPI service hosting the local Voyage-4-nano model, loaded once per process. Exposes a bounded-batch `embed(texts) -> vectors` interface with bounded inference concurrency; no synchronous CPU inference on the event loop. |
| `services/embedding-worker` | Worker pool consuming `new_chunk` events (one in-flight request per worker by default). Calls the embedding service, awaits vectors, and idempotently writes chunk/embedding records to Atlas — acknowledging the Redis event only after the write is durable. Owns Atlas chunk persistence (no separate writer service) and reconciles its own orphaned chunk artifacts. |

## Shared infrastructure (not services)

- **Redis** — list queues (`LPUSH` publish / `RPOP` consume) carrying small
  `new_file` / `new_chunk` events (event ID, artifact UUID, stage, routing/trace
  metadata only — no payloads). No broker-side ack: each worker's
  consume → process → deliver cycle is binding until completion, which bounds
  in-flight work to one item per worker; lost items are covered by run-level retry
  because the orchestrator never advances the branch cursor early.
- **Intermediate artifact store** — UUID-addressable source-file and chunk artifacts;
  may be a dedicated collection in the main Atlas deployment (configurable).
- **MongoDB Atlas** — chunk collection, run-state collection, and Atlas Vector Search
  index; index definitions are version-controlled and validated at startup.

## Container images

Each service directory carries its own `Dockerfile` (build context: the service
directory). Images run as a non-root user (uid 10001), take the indexing config as a
read-only mount at `/config/indexing.yaml`, and receive secrets (`ATLAS_URI`,
`REDIS_URL`, Git credentials) via the environment — referenced from the config as
`env:VAR_NAME` entries, never baked in.

```bash
docker build -t repo-embed-orchestrator services/orchestrator
docker build -t repo-embed-chunker      services/chunker-worker
docker build -t repo-embed-embedder     services/embedding-worker
docker build -t repo-embed-treesitter   services/tree-sitter-service
docker build -t repo-embed-embedding    services/embedding-service

docker run --rm -e ATLAS_URI -e REDIS_URL \
  -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-chunker
```

Notes:

- The embedding service installs the CPU-only torch build (CPU is the supported
  baseline, spec §4); for GPU nodes, rebuild with the matching CUDA torch index.
  Mount a volume at `/models` so the model download survives restarts.
- The two FastAPI services expose `/v1/health` and have a `HEALTHCHECK` against the
  default port 8000; adjust if `service.port` is overridden in config.
- Base images are pinned by minor tag; pin digests and lock dependency versions for
  production builds (spec §10). Scan images per platform policy.

## Kubernetes deployment

The Helm chart lives in `Infrastructure/` — see [Infrastructure/README.md](Infrastructure/README.md)
for install, secrets, and the full operations guide.

Day-to-day operation needs just two files at the repo root:

- **[inventory.yaml](inventory.yaml)** — the human-maintained inventory: which
  repository, branches, and paths get indexed (plus file extensions).
  Credentials are never here — `repository_url` stays an `env:` reference.
- **[scripts/repo-embed](scripts/repo-embed)** — the operator helper for anyone
  with cluster access (secrets must already exist in the namespace):
  - `scripts/repo-embed apply` — splices `inventory.yaml` into the chart's
    `values.yaml` (marker-delimited), validates the render, and upgrades the
    release. `EXTRA_VALUES=/path/to/overlay.yaml` layers environment-specific
    sizing on top.
  - `scripts/repo-embed run [name] [--wait]` — kicks off an ad-hoc indexing
    run without waiting for the daily schedule.
  - `scripts/repo-embed status` — pipeline pods, recent runs, last outcome.

## Key invariants

- Indexing state is tracked per `(repository_id, branch)`; cursors advance only after
  all required purge and indexing work succeeds — every run is safe to retry.
- The inventory-removal purge runs before Git change comparison; a purge failure stops
  the branch before diffing and leaves cursor and snapshot unchanged.
- Chunk identity includes `repository_id`, `branch`, and canonical repository-relative
  `source_path`; content checksums are separate from UUID artifact identity.
- Workers delete a consumed input artifact only after stage output is durable and any
  next-stage event is published — and before fetching the next queue item.
- Retries are capped at three per job after the initial attempt; schedule is daily.
