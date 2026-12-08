# repo-embed Helm Chart

Deploys the repository chunking and embedding service to Kubernetes: the
orchestrator as a direct CronJob (MVP deployment, spec §4), the chunker and
embedding worker pools as Deployments, and the internal Tree-sitter and
embedding FastAPI services behind ClusterIP Services.

```text
CronJob (daily)            Deployments (long-lived)          Services (internal)
┌──────────────────┐       ┌───────────────────────┐         ┌──────────────────┐
│   orchestrator   │──▶    │ chunker × N           │──────▶  │ tree-sitter:8000 │
│  (per-run Job)   │       │ embedder × N          │──────▶  │ text-parser:8000 │
└──────────────────┘       └───────────────────────┘         │ embedding:8000   │
        │                            │                       └──────────────────┘
        ▼                            ▼
   MongoDB Atlas ◀────────── Redis queues + artifact store
```

## Prerequisites

1. **Images** — build and publish the five service images (see the root
   README), tagged to match this chart's `appVersion`, or override
   `*.image.repository` / `*.image.tag` in your values.
2. **Secret** — the chart never creates or templates credentials (spec §10).
   Create one before installing:

   ```bash
   kubectl create namespace repo-embed
   kubectl -n repo-embed create secret generic repo-embed-secrets \
     --from-literal=ATLAS_URI='mongodb+srv://...' \
     --from-literal=REDIS_URL='redis://repo-embed-repo-embed-redis:6379/0'
   # plus any Git credentials your repository_url / env: entries reference
   ```

   With the embedded dev Redis enabled (default), its URL is
   `redis://<release>-repo-embed-redis:6379/0`. For production, set
   `redis.embedded.enabled=false` and point `REDIS_URL` at a managed,
   TLS-enabled Redis.

## Private Git repositories

The orchestrator clones with read-only credentials (spec §10). The pattern:
the credential-bearing clone URL lives **in the Secret, not in config** —
`config.repository_url` just names the secret key:

```bash
kubectl -n repo-embed create secret generic repo-embed-secrets \
  --from-literal=ATLAS_URI='mongodb+srv://...' \
  --from-literal=REDIS_URL='redis://...' \
  --from-literal=GIT_CLONE_URL='https://x-access-token:<TOKEN>@github.com/10gen/docs-mongodb-internal.git'
```

```yaml
# my-values.yaml
config:
  repository_url: "env:GIT_CLONE_URL"   # resolved at run start, redacted in logs
  repository_id: "docs-mongodb-internal"
```

Token options, least privilege first (spec §10 prefers short-lived):

- **GitHub App installation token** — the production answer: read-only
  `Contents` on exactly this repo, short-lived, auditable. Mint it in an
  init container or via an external-secrets integration and refresh the
  secret.
- **Fine-grained PAT** — read-only `Contents` on the single repo. For orgs
  enforcing SAML SSO (10gen does), the PAT must be **SSO-authorized** for the
  org or clones fail with 403.
- **SSH deploy key** — read-only key on the repo; mount it as a secret and
  point `GIT_SSH_COMMAND` at it via `env`. Works, but key rotation is manual.

Two operational notes:

- **Credential redaction is built in**: `env:` references are logged as-is
  (they name, not contain, secrets) and literal URLs get userinfo stripped in
  the startup `config_loaded` log and in all Git error messages.
- **Large repos**: the run's local Git mirror is ephemeral by default, so
  every run is a full bare clone — at ~1 GB for `docs-mongodb-internal` you
  want `orchestrator.workDir.persist: true`, which mounts a PVC at `/work`
  and makes every run after the first an incremental fetch. Size the PVC at
  roughly 2× the repo's packed size.

## Atlas setup

Vector Search indexes aren't creatable via pymongo, so this one step is
deploy-time tooling (spec §9.3) — the orchestrator creates the regular
pymongo indexes itself at startup. The version-controlled definition lives in
[`atlas/vector-index.json`](atlas/vector-index.json): `embedding` field,
**1024 dimensions, cosine** (matching `MongoDB/voyage-4-nano`), with
`repository_id` and `branch` as filter fields (spec §9.1 retrieval filters).

```bash
atlas clusters search indexes create \
  --clusterName <your-cluster> \
  --file Infrastructure/atlas/vector-index.json
atlas clusters search indexes list --clusterName <your-cluster> \
  --db repo_embed --collection chunks   # wait for status READY
```

If `embedding.model` ever changes, its `/v1/health` `dimensions` is the
source of truth for `numDimensions` — recreate the index and re-index from
scratch (delete the branch's `indexing_state` document so the next run
re-embeds). Never mix vectors from different models in one index.

## Installing

```bash
helm install repo-embed ./Infrastructure -n repo-embed --values my-values.yaml
```

`my-values.yaml` minimally overrides `config.repository_url`,
`config.repository_id`, and `config.inventory` (the indexable
branches/paths — the inventory is authoritative, spec §5).

## Configuring what gets indexed

Everything under `config:` lands verbatim in the mounted `indexing.yaml`. A
worked example covering the inventory and the commonly tuned knobs:

```yaml
# my-values.yaml
existingSecret: repo-embed-secrets

config:
  repository_url: "https://github.com/example/widgets.git"
  repository_id: "widgets"            # stable logical ID in Atlas metadata —
                                      # never a checkout path or clone URL

  # --- Inventory: which branches and paths get indexed (spec §5) ---------
  inventory:
    # Shared roots, applied to every branch unless the branch overrides them.
    include_paths: ["src"]
    exclude_paths: ["src/generated"]  # carve-outs from the include roots
    branches:
      main: {}                        # inherits the shared paths as-is
      develop:
        include_paths: ["src", "tools"]       # REPLACES the shared list —
        exclude_paths: ["src/experimental"]   # it does not merge with it
      release/2.x:
        include_paths: ["src"]                # same list, pinned explicitly
        # no exclude_paths key → inherits ["src/generated"]

  # --- File eligibility ---------------------------------------------------
  include_extensions:                 # optional; this is the documented
    [".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java",
     ".kt", ".kts", ".scala", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp",
     ".cs", ".rb", ".php", ".swift", ".sh", ".bash"]   # default list
  max_file_bytes: 1048576             # optional; files over the limit are…
  oversized_policy: skip              # …"skip" (default) or "error"

  # --- Chunking (spec §7.2) ----------------------------------------------
  chunking:
    strategy: logical-section         # default
    max_tokens: 800                   # UNSET by default — whole sections are
    overlap_tokens: 80                # preserved unless you set this; overlap
                                      # applies only when splitting by size

  # --- Embedding (spec §8) -------------------------------------------------
  embedding:
    model: MongoDB/voyage-4-nano      # public on Hugging Face (Apache-2.0),
                                      # 1024-dim, cosine — a sentence-
                                      # transformers model, loaded locally
    prompt_name: "document"           # asymmetric retrieval model: index with
                                      # the document prompt, query with "query"
    batch_size: 16                    # unset/conservative until benchmarked
    max_concurrent_inference_per_instance: 1  # per-service-instance ceiling
    device: auto                      # auto | cpu | a GPU device

  # --- Atlas / Redis / retry ---------------------------------------------
  atlas:
    uri: "env:ATLAS_URI"              # secret reference, never the value
    database: repo_embed
    chunk_collection: chunks
    state_collection: indexing_state
  redis:
    url: "env:REDIS_URL"
  retry:
    max_retries_per_job: 3            # hard cap; higher values are invalid
```

Ground rules that bite people:

- **A branch entry *replaces*, not merges.** `develop.include_paths:
  ["src", "tools"]` indexes exactly those two roots — the shared list is not
  added to it. Omit the key (or set it null) to inherit.
- **Paths are canonical repo-relative and segment-safe** (spec §6.1):
  excluding `src/gen` does not touch `src/generated-code`, and `src` matches
  `src/...` only on whole path segments.
- **Excludes carve out of includes.** A file is indexed when it sits under an
  include root and under no exclude path.
- **Narrowing coverage purges.** Removing an include entry or adding an
  exclude that covers already-indexed files deletes those chunks at the start
  of the next run, before the Git diff (spec §6.1) — that's the design, but
  don't be surprised by it.
- **Widening coverage is not retroactive (known gap).** Removing an exclude
  makes those paths eligible, but unchanged files under them aren't in the
  Git diff, so they aren't indexed until they change or the branch is
  reindexed from scratch.
- **Don't set `services.tree_sitter_url` / `services.embedding_url` /
  `services.text_parser_url`** — the chart injects them from its own Service
  names; anything you set is overwritten.
- **Indexing a docs repo?** The default `include_extensions` list contains no
  prose extensions. Add them explicitly, e.g.
  `config.include_extensions: [".py", ".md", ".rst", ".txt", ".mdx"]` — prose
  files are routed to the text parser service (heading-hierarchy chunking),
  code files to Tree-sitter.

## Updating the indexing config

How the plumbing works, since it matters for updates:

- `values.yaml → config:` is rendered into a **ConfigMap**
  (`<release>-repo-embed-config`), mounted **read-only at
  `/config/indexing.yaml`** in every pod. The chart injects
  `services.tree_sitter_url` / `services.embedding_url` itself, so the config
  always matches the deployed topology.
- The mount is a **whole-ConfigMap volume** (no `subPath`), so Kubernetes
  *does* push content updates into running pods — but **every service reads
  the file exactly once at process start**. A changed file alone does not
  reconfigure a running process.
- To bridge that, every pod template carries a `checksum/config` annotation
  over the config: when `helm upgrade` changes the ConfigMap, the annotation
  changes too, and the rollout happens automatically.

The blessed update path for **inventory changes** (what gets indexed) is the
operator script: edit `inventory.yaml` at the repo root, then
`scripts/repo-embed apply` — it splices the inventory into the values file's
marker-delimited managed region, validates the render, and upgrades. For
everything else (sizing, schedules, model settings), edit your values overlay
and upgrade by hand:

```bash
# Inventory change (branches / paths / extensions / repo):
$EDITOR inventory.yaml && scripts/repo-embed apply

# Any other values change:
helm upgrade repo-embed ./Infrastructure -n repo-embed --values my-values.yaml

# Watch the rollout:
kubectl -n repo-embed rollout status deploy/repo-embed-repo-embed-chunker
kubectl -n repo-embed rollout status deploy/repo-embed-repo-embed-embedder
```

What each component does with a config change:

| Component | Picks up new config |
| --- | --- |
| Deployments (chunker, embedder, tree-sitter, embedding) | Automatically — `checksum/config` triggers a rolling restart |
| CronJob (orchestrator) | On its next scheduled or manual run — each Job is a fresh process |
| `runNow` hook Job | Immediately at upgrade time, if enabled |

Two cautions:

- **Don't `kubectl edit` the ConfigMap directly.** The edit drifts from your
  values (the next `helm upgrade` silently reverts it), and running worker
  processes won't notice anyway — they read config once at startup. If you
  ever do it in an emergency, follow with
  `kubectl -n repo-embed rollout restart deploy -l app.kubernetes.io/instance=repo-embed`.
- **Config validation is fail-fast**: a malformed config exits the process
  before any work starts, so a bad update surfaces as a pod that won't
  become ready — check `kubectl logs` and `helm history`, then roll back with
  `helm rollback repo-embed -n repo-embed`.

## Kicking off a run manually

Runs are scheduled (daily by default); nothing in Git triggers them — each
run diffs the configured branches and no-ops cleanly when nothing changed.
You gotta start somewheres, so there are three ways to fire one off by hand:

**The operator script** (easiest): `scripts/repo-embed run --wait` — creates
the Job, waits, and prints the outcome.

**One-off, no helm involvement** — clone the CronJob into a Job:

```bash
kubectl -n repo-embed create job manual-run-1 \
  --from=cronjob/repo-embed-repo-embed-orchestrator
kubectl -n repo-embed logs job/manual-run-1 -f
```

**At install/upgrade time** — flip `orchestrator.runNow`:

```bash
helm upgrade repo-embed ./Infrastructure -n repo-embed \
  --reuse-values --set orchestrator.runNow=true
```

This creates a `post-install,post-upgrade` hook Job using the exact same pod
spec as the CronJob. `before-hook-creation` swaps in a fresh Job each time,
so re-applying the flag re-triggers a run.

Either way, overlap with a scheduled run is safe: `concurrencyPolicy: Forbid`
covers CronJob-spawned Jobs, and the orchestrator's Atlas lease serializes
branch advancement beyond that (spec §9.2). A run that finds the branch
already current exits successfully as a no-op.

## Other knobs

| Value | Default | Purpose |
| --- | --- | --- |
| `orchestrator.schedule` | `0 2 * * *` | Daily run schedule (spec §10) |
| `orchestrator.backoffLimit` | `3` | Job retries after the initial attempt — **hard-capped at 3**, the chart refuses to render higher (spec §5, §10) |
| `orchestrator.workDir.persist` | `false` | PVC-backed Git mirror reused across runs; enable for large repos |
| `chunker.replicaCount` | `2` | Chunker pool size; bounds parse-request concurrency |
| `embedder.replicaCount` | `2` | Embedding pool size — one in-flight event per worker, so this *is* `embedding.worker_replicas` (spec §8) |
| `embedding.modelCache.enabled` | `true` | PVC for the model download; `false` → `emptyDir` |
| `textParser.enabled` | `true` | Deploy the prose parsing service and route `.md`/`.mdx`/`.rst`/`.txt` to it |
| `redis.embedded.enabled` | `true` | Dev-grade in-cluster Redis; disable for production |

## Uninstalling

```bash
helm uninstall repo-embed -n repo-embed
# hook Jobs and the model-cache PVC are not removed by uninstall:
kubectl -n repo-embed delete job -l app.kubernetes.io/component=orchestrator
kubectl -n repo-embed delete pvc -l app.kubernetes.io/component=embedding
```

Indexed content in Atlas is untouched by uninstall; delete the chunk and
run-state collections separately if you want a clean slate.
