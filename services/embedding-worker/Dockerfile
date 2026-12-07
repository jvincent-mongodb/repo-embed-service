# syntax=docker/dockerfile:1
# Embedding worker pool (spec §3.5, §7.3, §8, §9). Scale with
# embedding.worker_replicas; each process keeps one event in flight.
#
#   docker build -t repo-embed-embedder services/embedding-worker
#   docker run --rm -e ATLAS_URI -e REDIS_URL \
#     -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-embedder
#
# Base image pinned by minor tag; pin a digest and lock dependency versions
# for production builds (spec §10).
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Least privilege: run as a non-root user (spec §10).
RUN useradd --create-home --uid 10001 appuser
USER appuser

ENTRYPOINT ["repo-embed-embedder"]
CMD ["--config", "/config/indexing.yaml"]
