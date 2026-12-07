# syntax=docker/dockerfile:1
# Text parsing service: structural parsing of prose documents
# (Markdown/MDX, reStructuredText, plain text).
#
#   docker build -t repo-embed-textparse services/text-parser-service
#   docker run --rm -p 8000:8000 \
#     -v "$PWD/indexing.yaml:/config/indexing.yaml:ro" repo-embed-textparse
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

EXPOSE 8000
# Default listen address is service.host/port 0.0.0.0:8000; if the config
# overrides the port, adjust this check (and EXPOSE) to match.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=4)" || exit 1

ENTRYPOINT ["repo-embed-textparse"]
CMD ["--config", "/config/indexing.yaml"]
