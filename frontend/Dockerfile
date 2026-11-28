# Frontend: read-only dashboard (FastAPI + Jinja2).
# Tag for people, digest for the exact image (the tag is re-pushed with Debian security fixes;
# Dependabot updates both)
FROM python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first: this layer is cached until requirements.txt changes.
# requirements.txt is the generated lock file: exact versions of every package
# (including transitive ones) with hashes, so pip refuses anything else.
COPY requirements.txt .
# pip itself is removed afterwards: the application never needs it at runtime,
# and its bundled libraries (pip/_vendor) would only add CVEs to the image
RUN pip install --require-hashes -r requirements.txt \
    && pip uninstall --yes pip

COPY app/ ./app/

# Same UID/GID as the collector image (shared trigger volume)
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data /trigger \
    && chown app:app /data /trigger
USER app

ENV DASHBOARD_DB_PATH=/data/docker_status.db \
    DASHBOARD_TRIGGER_DIR=/trigger

EXPOSE 8000

# The slim image has no curl, so the check uses Python's standard library
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

# 0.0.0.0 inside the container is needed for port publishing to work;
# docker-compose.yml publishes it on the host's 127.0.0.1 by default
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
