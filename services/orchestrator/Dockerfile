# syntax=docker/dockerfile:1
# Run orchestrator (spec §3.1, §3.2, §6).
#
#   docker build -t repo-embed-orchestrator services/orchestrator
#   docker run --rm -e ATLAS_URI -e REDIS_URL -e GIT_TOKEN \
#     -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-orchestrator
#
# Base image pinned by minor tag; pin a digest and lock dependency versions
# for production builds (spec §10).
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# The repository adapter shells out to the git CLI (TLS via ca-certificates,
# already in the base image).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Least privilege: run as a non-root user (spec §10).
RUN useradd --create-home --uid 10001 appuser
USER appuser

# Secrets arrive via the environment and are referenced from the config file
# as env:VAR_NAME entries; the config itself is mounted, never baked in.
ENTRYPOINT ["repo-embed-orchestrator"]
CMD ["--config", "/config/indexing.yaml"]
