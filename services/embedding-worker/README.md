# Embedding Worker Pool

Workers consuming `new_chunk` events and owning Atlas persistence for chunk records
(spec §3.5, §7.3, §8, §9).

## Usage

```bash
pip install -e services/embedding-worker
ATLAS_URI=mongodb+srv://... REDIS_URL=redis://... \
  repo-embed-embedder --config indexing.yaml
```

Reads the same versioned config file as the orchestrator, validating only the
sections this stage needs (`redis`, `atlas`, `pipeline`, `embedding`,
`services`, `worker`, `retry`). `services.embedding_url` and
`atlas.chunk_collection` are required. Deploy `embedding.worker_replicas`
replicas for the pool; each process runs binding single-event cycles
(`max_inflight_per_worker = 1`), so pool size bounds worker-side request
concurrency.

## Layout

```
src/repo_embed_embedder/
├── cli.py           # entry point, signal-driven clean shutdown
├── worker.py        # binding consume → embed → write → report → delete cycle
├── embed_client.py  # versioned HTTP client for the embedding service (/v1/embed)
├── writer.py        # idempotent Atlas upserts, bounded bulk writes
├── models.py        # chunk record construction, deterministic _id
├── reconciler.py    # orphan chunk-artifact GC (never deletes referenced IDs)
├── queue.py         # BRPOP/LPUSH Redis list access
├── artifacts.py     # Mongo artifact store: get/delete + orphan scan
├── state.py         # record_file_outcome reporter (success and failure)
├── config.py        # this stage's view of the shared config file
└── retries.py       # in-place bounded retry (no broker redelivery with lists)
```

Chunk records use a deterministic `_id` over
`repository_id | branch | source_path | source_commit | chunk_index`, written
with `ReplaceOne(..., upsert=True)`, so redelivery or a retried run never
duplicates a file's chunks (spec §6.3). When `embedding.batch_size` is unset,
requests are split at the same conservative internal cap the service applies.

Responsibilities:

- Consume one `new_chunk` event at a time by default (`max_inflight_per_worker = 1`)
  with `RPOP`; worker-pool size bounds worker-side request concurrency. The whole
  consume → embed → write cycle is binding: the worker does not pop the next event
  until the chunk + embedding record is durably written to Atlas (with list queues
  there is no broker ack; a crash mid-item is covered by run-level retry since the
  orchestrator never advances the branch cursor early).
- Retrieve the chunk artifact by UUID; call the shared embedding service over HTTP and
  **await** the vector result — no fire-and-forget background tasks.
- Write the chunk + embedding record to Atlas idempotently (deterministic IDs or
  idempotent upsert selector including `repository_id`, `branch`, and canonical
  repository-relative `source_path`), with bounded bulk writes and backoff on
  transient Atlas errors; permanent failures surface in run status and logs.
- Store the model identifier and embedding dimension on records so incompatible
  vectors are never mixed silently.
- Retry transient errors with bounded backoff; on permanent failure report the
  file's terminal failure via `record_file_outcome` in the run-state document — the
  branch cursor is never advanced for a failed run.
- Report each source file's terminal outcome to the run-state document so the
  orchestrator's pending count is covered (see below).

## Completion contract with the orchestrator

The orchestrator advances the branch cursor only after every dispatched file
reaches a terminal state. It records `active_run.pending` in the run-state
document and waits for `completed + failed` to cover it (see
`services/orchestrator/src/repo_embed_orchestrator/stores.py`).

This worker pool owns terminal outcome reporting, one `new_chunk` event per
source file:

- After all of the file's chunks are durably written to Atlas, call
  `record_file_outcome(repository_id, branch, run_id, source_path, ok=True)`,
  then delete the consumed chunk artifact and only then pop the next event.
- On permanent failure (retries exhausted), call `record_file_outcome(...,
  ok=False, error=...)` with a sanitized error, then delete the consumed chunk
  artifact (its chunks were already deleted by the orchestrator before dispatch,
  so a retried run regenerates them) and move on — do not leave the run pending.
- On transient failure, retry with bounded backoff **in place** (the binding
  cycle means the item stays with this worker; there is no broker redelivery
  with `LPUSH`/`RPOP`).
- Every `new_file` event the orchestrator dispatched must resolve to exactly one
  terminal outcome for the run to complete; an unreported file fails the run via
  the orchestrator's completion timeout.
- After the write succeeds, delete the consumed chunk artifact (retrying deletion
  idempotently) before popping the next event.
- Reconcile garbage: remove orphaned chunk artifacts left by crashes (post-ack,
  pre-delete) or failed runs, per a defined retention policy — without ever deleting
  an artifact still referenced by a queued or in-flight event. Reconciliation is
  layered into this worker pool, not a separate service.

Atlas run-state (branch cursors, `applied_inventory` snapshots, leases) and index
definitions are shared infrastructure concerns managed by the orchestrator and
validated at deploy/startup time — they are not a separate writer service.
