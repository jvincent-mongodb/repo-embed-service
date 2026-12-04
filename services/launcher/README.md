# Launcher

Long-lived launcher that submits a distinct, bounded Kubernetes Job per indexing run
(preferred deployment; a standard CronJob is acceptable for the MVP). Runs once daily
by default.

Responsibilities (spec §3.1, §4):

- Start scheduled runs and assign a unique run ID.
- Apply concurrency and duplicate-run controls before submitting work.
- Create one bounded run Job per run; preserve a per-run manifest, logs, and outcome
  metadata.
- Use narrowly scoped Kubernetes API permissions (create/observe only the required Jobs).

Non-responsibilities: parsing, embedding, and per-file work — those belong to the run
Job and downstream worker pools.
