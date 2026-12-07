# Chunker Worker Pool

Workers consuming `new_file` events and producing embedding-ready chunks (spec §3.4,
§7.2, §7.3).

## Usage

```bash
pip install -e services/chunker-worker
ATLAS_URI=mongodb+srv://... REDIS_URL=redis://... \
  repo-embed-chunker --config indexing.yaml
```

Reads the same versioned config file as the orchestrator, validating only the
sections this stage needs (`redis`, `atlas`, `pipeline`, `chunking`, `services`,
`worker`, `retry`). `services.tree_sitter_url` is required. Deploy N replicas for
the worker pool; each process runs binding single-event cycles, so pool size bounds
concurrency.

## Layout

```
src/repo_embed_chunker/
├── cli.py             # entry point, signal-driven clean shutdown
├── worker.py          # the binding consume → parse → chunk → publish → delete cycle
├── chunker.py         # logical-section post-processing, size/overlap policy, fallback
├── tokens.py          # pluggable token estimation (heuristic default, ≈4 chars/token)
├── parser_client.py   # versioned HTTP client for the Tree-sitter service (/v1/parse)
├── reconciler.py      # orphan source-file artifact GC (never deletes referenced IDs)
├── queue.py           # BRPOP/LPUSH Redis list access
├── artifacts.py       # Mongo artifact store: get/put/delete + orphan scan
├── state.py           # record_file_outcome reporter (failures only)
├── config.py          # this stage's view of the shared config file
├── retries.py         # in-place bounded retry (no broker redelivery with lists)
└── models.py          # chunk artifact + new_chunk event contracts
```


Responsibilities:

- Consume a `new_file` event with `RPOP`; retrieve the source-file artifact by UUID.
  The whole consume → parse → chunk → publish cycle is binding: the worker does not
  pop the next event until its chunk artifact is durable and the `new_chunk` event is
  published (this is the one-item-in-flight bound; with list queues there is no
  broker ack, and a crash mid-item is covered by run-level retry since the
  orchestrator never advances the branch cursor early).
- Call the Tree-sitter FastAPI service and await its structured parse response.
- Apply logical-section chunking: preserve whole sections by default (no size target
  unless `chunking.max_tokens` is explicitly set); split oversized sections at
  progressively smaller syntax-aware boundaries; apply configured overlap only when
  splitting by size; use a deterministic text-based fallback splitter for unsupported
  or unparseable files.
- Skip/report empty chunks (never write zero-length embeddings); record the chunking
  strategy and parser/version metadata on every chunk.
- Store the chunk artifact under a UUID and publish a `new_chunk` event.
- Keep the consumed input artifact until all stage output is durable and the
  next-stage event is published; then delete the input artifact before popping the
  next event. All steps are idempotent so a re-run is safe.
- Reconcile garbage: remove orphaned source-file artifacts left by crashes
  (post-ack, pre-delete) or failed runs, per a defined retention policy — without
  ever deleting an artifact still referenced by a queued or in-flight event.
  Reconciliation is layered into this worker pool, not a separate service.

## Completion contract with the orchestrator

The orchestrator advances the branch cursor only after every dispatched file
reaches a terminal state. It records `active_run.pending` in the run-state
document and waits for `completed + failed` to cover it (see
`services/orchestrator/src/repo_embed_orchestrator/stores.py`).

This worker pool's part of the contract:

- One `new_chunk` event per source file: the chunk artifact for a file contains
  that file's full chunk list, and exactly one `new_chunk` event is published per
  consumed `new_file` event. This keeps per-file completion tracking unambiguous
  for the embedding worker.
- If the file cannot be chunked (artifact missing/corrupt, permanent downstream
  error), call `record_file_outcome(repository_id, branch, run_id, source_path,
  ok=False, error=...)` so the run fails instead of hanging — the branch cursor is
  then not advanced and the run is safe to retry.
- Do not call `record_file_outcome(ok=True)` on success: the file's terminal
  success is reported by the embedding worker after the Atlas write is durable.
