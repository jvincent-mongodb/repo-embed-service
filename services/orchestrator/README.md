# Run Orchestrator

The per-run Job that coordinates an indexing run (spec §3.1, §3.2, §6). The
repository adapter is folded into this service rather than deployed separately.

[Development spec](https://docs.google.com/document/d/1dEGuNk9VT_rct89N-KsQucUBvfvT_w3KmBoq_iVTy5I/edit?tab=t.0)

## Responsibilities

- Create a unique run ID; load and validate the inventory before any Git comparison.
- Act as the repository adapter: authenticate to Git with least-privilege, read-only
  credentials (short-lived or mounted secrets; never embedded in images, config, logs,
  or checkout metadata) over TLS; resolve configured branches to target commit SHAs;
  read file contents at the target commit; classify transient Git/network failures for
  bounded retry (≤3 retries after the initial attempt) and fail fast on permanent
  errors.
- Derive effective per-branch inventory and diff it against the last successfully
  applied inventory snapshot; purge Atlas chunks for removed coverage (matching
  canonical paths on complete path-segment boundaries) **before** computing the Git
  changed-path set. A purge failure stops the branch without advancing its cursor.
- Compute the changed-path set by comparing the last successfully indexed tree
  directly with the target tree (additions, modifications, deletions; rename
  detection disabled, so a rename is delete-old + add-new). Force-pushes and
  non-fast-forwards flow through the same comparison; if the saved commit is
  unavailable or a complete comparison cannot be produced, fall back to full
  reconciliation against the target tree.
- Before dispatching replacement work, delete existing Atlas chunks for every
  modified, deleted, renamed-old, and newly-excluded path.
- For each eligible added/updated file: store a UUID-backed source-file artifact in
  intermediate storage and `LPUSH` a `new_file` event to Redis.
- Advance the branch cursor and applied inventory snapshot only after all required
  purge and indexing work succeeds; record target SHA, prior SHA, per-outcome counts,
  and path-level failures.

Exit codes: `0` = all branches succeeded (including no-op runs), `1` = required work
failed or state could not be committed, `2` = configuration invalid.

## Usage

```bash
pip install -e services/orchestrator
ATLAS_URI=mongodb+srv://... REDIS_URL=redis://... \
  repo-embed-orchestrator --config indexing.yaml
```

`atlas.uri` and `redis.url` may be written as `env:VAR_NAME` references so no
credential appears in config or logs. The effective configuration is logged at
startup with secrets redacted.

```yaml
# indexing.yaml
repository_url: https://github.com/org/repo.git
repository_id: my-repo
inventory:
  include_paths: [src]
  branches:
    main:
      include_paths: [src, tools]
    release/2.x:
      include_paths: [src]
      exclude_paths: [src/experimental]
atlas:
  uri: env:ATLAS_URI
  database: embeddings
  chunk_collection: chunks
  state_collection: run_state
redis:
  url: env:REDIS_URL
```

## Layout

```
src/repo_embed_orchestrator/
├── cli.py             # entry point: config load, store wiring, exit codes
├── config.py          # config/inventory schema + validation (spec §5)
├── orchestrator.py    # per-branch run flow (spec §6)
├── inventory.py       # effective inventory, snapshot diffs, purge specs
├── paths.py           # canonical paths, segment-safe matching
├── git.py             # repository adapter: fetch, tree diff, file reads
├── changes.py         # diff output interpretation
├── models.py          # artifact / event / run-count contracts (spec §7.3)
├── stores.py          # store protocols + worker completion contract
├── mongo.py           # Atlas chunk/state/artifact stores + indexes
├── redis_queue.py     # LPUSH publisher (workers RPOP)
├── retries.py         # transient classification, bounded backoff (≤3 retries)
└── logging_config.py  # structured JSON logs, secrets never logged
```

## Contracts with the worker pools

- **Queue:** Redis lists. The orchestrator publishes with `LPUSH`; workers consume
  with `RPOP`. Messages are small (event ID, artifact UUID, event type, stage,
  routing/trace metadata) — never file payloads.
- **Completion:** the orchestrator records `active_run.pending` in the run-state
  document and waits for `completed + failed` to cover it. Workers must call
  `record_file_outcome` (see `stores.py`) with each source file's terminal state.
  On timeout or any failure the branch cursor is not advanced and the run exits
  non-zero — safe to retry, since all deletes and writes are idempotent.
- **Lost events:** `LPUSH`/`RPOP` has no broker-side ack. A worker that crashes
  mid-item leaves the run's pending count uncovered, so the run fails and retries;
  the cursor never advances early.

## Notes and open decisions (spec §14)

- The Atlas Vector Search index (dimensions/metric matching the model) is managed
  by Atlas search-index tooling at deploy time, not created by this service.
- Source-file artifact contents are stored in the artifact collection; keep
  `max_file_bytes` well under the 16 MB document limit.
- Known inventory edge: removing an *exclude* entry does not retroactively index
  previously excluded files that are otherwise unchanged (spec only defines purge
  behavior for removed coverage). See the TODO in `inventory.py` for a planned
  ad-hoc run scoped to a newly un-excluded path.
