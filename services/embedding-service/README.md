# Embedding Service

Internal FastAPI service hosting the local Voyage-4-nano model (spec §3.5, §8).

## Usage

```bash
pip install -e 'services/embedding-service[model]'
repo-embed-embedding --config indexing.yaml
```

Reads the same versioned config file as the orchestrator, validating only the
sections this stage needs (`embedding`, `service`). Relevant settings:
`embedding.model` (default `voyage-4-nano`), `embedding.batch_size` (unset by
default; a conservative internal cap bounds request batches until configured),
`embedding.max_concurrent_inference_per_instance`, `embedding.cpu_threads`,
`embedding.device` (`auto` | `cpu` | GPU device), and `service.host`/`port`.

Endpoints:

- `POST /v1/embed` — `{"texts": [...]}` → `{"vectors", "model", "dimensions"}`.
  422 for contract violations (empty or oversized batch), 503 for transient
  inference errors (bounded client retry), 500 for permanent ones.
- `GET /v1/health` — model identifier, dimension, and effective limits.

## Layout

```
src/repo_embed_embedding/
├── cli.py       # entry point; loads the model once, fail fast on init errors
├── service.py   # FastAPI app factory: /v1/embed + /v1/health
├── runner.py    # bounded inference executor + batch/vector validation
├── model.py     # backend interface + sentence-transformers adapter
└── config.py    # this stage's view of the shared config file
```

Responsibilities:

- Load the model once per service process — never per queue worker.
- Expose a stable, bounded-batch `embed(texts) -> vectors` interface; validate vector
  count and dimensions before returning.
- Enforce a service-side ceiling on concurrent model executions per instance; bound
  batch size/token count as well as request count.
- Never run synchronous CPU inference on the event loop; use a bounded inference
  runner/executor and set native runtime CPU thread limits to fit the instance
  allocation. CPU execution is the supported baseline; GPU is optional.
- Fail fast on model initialization errors; classify transient inference errors for
  bounded retry.
- Surface the model identifier and embedding dimension so records and the Atlas vector
  index stay consistent (no silently mixed incompatible vectors). The reported
  dimension is self-calibrated from a real embedding at load time — some models
  report a dimension that disagrees with their actual output (voyage-4-nano
  reports 2048 via the runtime but emits 1024-length vectors; 1024 is what the
  index and records must use).
- Apply the configured `embedding.prompt_name` when encoding (asymmetric
  retrieval models such as voyage-4-nano: index with the `document` prompt;
  consumers should embed queries with the model's `query` prompt). CPU
  inference forces float32 (the model's default bfloat16 is significantly
  slower on CPU).
