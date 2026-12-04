# Embedding Service

Internal FastAPI service hosting the local Voyage-4-nano model (spec §3.5, §8).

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
  index stay consistent (no silently mixed incompatible vectors).
