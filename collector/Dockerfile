# Collector: reads Docker Engine API, writes SQLite.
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

# Non-root user. UID/GID 10001 is shared with the frontend image so both can
# use the trigger volume. Docker socket access is granted at runtime with
# `group_add` (the socket's group ID differs between hosts).
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data /trigger \
    && chown app:app /data /trigger
USER app

# The heartbeat file lives in /tmp: with a read-only root filesystem,
# Compose mounts a writable tmpfs there
ENV COLLECTOR_DB_PATH=/data/docker_status.db \
    COLLECTOR_TRIGGER_DIR=/trigger \
    COLLECTOR_HEARTBEAT_FILE=/tmp/collector.heartbeat

# Healthy while the heartbeat file is fresh (see app/healthcheck.py)
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "app.healthcheck"]

CMD ["python", "-m", "app.main"]
