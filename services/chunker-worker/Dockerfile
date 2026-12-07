# syntax=docker/dockerfile:1
# Chunker worker pool (spec §3.4, §7.2, §7.3). Scale with replicas; each
# process runs binding single-event cycles.
#
#   docker build -t repo-embed-chunker services/chunker-worker
#   docker run --rm -e ATLAS_URI -e REDIS_URL \
#     -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-chunker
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

ENTRYPOINT ["repo-embed-chunker"]
CMD ["--config", "/config/indexing.yaml"]
