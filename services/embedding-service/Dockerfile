# syntax=docker/dockerfile:1
# Embedding service hosting the local Voyage-4-nano model (spec §3.5, §8).
#
#   docker build -t repo-embed-embedding services/embedding-service
#   docker run --rm -p 8000:8000 -v embedding-model-cache:/models \
#     -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-embedding
#
# Base image pinned by minor tag; pin a digest and lock dependency versions
# for production builds (spec §10).
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# CPU is the supported execution baseline (spec §4): install the CPU-only
# torch build first so sentence-transformers does not pull the multi-GB CUDA
# wheels. For GPU nodes, build with the matching CUDA torch index instead.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir '.[model]'

# Model cache: mount a volume here so the download survives container
# restarts (spec §4 allows ephemeral or mounted caches).
ENV HF_HOME=/models
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /models \
    && chown -R appuser:appuser /models
USER appuser

EXPOSE 8000
# The model loads before the server accepts traffic (fail fast), so allow a
# generous start period. Default port 8000; adjust with service.port.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=4)" || exit 1

ENTRYPOINT ["repo-embed-embedding"]
CMD ["--config", "/config/indexing.yaml"]
