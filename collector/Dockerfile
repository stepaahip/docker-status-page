# Collector: reads Docker Engine API, writes SQLite.
# Tag for people, digest for the exact image (the tag is re-pushed with Debian security fixes;
# Dependabot updates both)
FROM python:3.14.11-slim-trixie@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e

# Debian security fixes published after the base image was built: the official Python image is
# rebuilt less often than Debian ships fixes (e.g. glibc, OpenSSL), and Trivy fails CI on HIGH
# findings that already have a fix. Upgrades only installed packages; installs nothing new.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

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
# use the trigger volume. The collector has no Docker socket: it reaches the
# Docker API through the read-only docker-proxy service (DOCKER_HOST).
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data /trigger \
    && chown app:app /data /trigger \
    # No setuid/setgid programs (su, mount, passwd, ... from the base image): nothing in the
    # image can gain other rights, even without no-new-privileges at runtime
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
# Numeric, so a runtime can check "not root" without reading the image's /etc/passwd
USER 10001:10001

# The heartbeat file lives in /tmp: with a read-only root filesystem,
# Compose mounts a writable tmpfs there
ENV COLLECTOR_DB_PATH=/data/docker_status.db \
    COLLECTOR_TRIGGER_DIR=/trigger \
    COLLECTOR_HEARTBEAT_FILE=/tmp/collector.heartbeat

# Healthy while the heartbeat file is fresh (see app/healthcheck.py)
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "app.healthcheck"]

# Version information, passed as build arguments by CI (from the git tag) or by
# `docker compose build` (see .env.example). Defined last: a new version does not
# invalidate the cached layers above.
ARG APP_VERSION=dev
ARG GIT_COMMIT=""
ARG BUILD_DATE=""
ENV APP_VERSION=${APP_VERSION} \
    GIT_COMMIT=${GIT_COMMIT} \
    BUILD_DATE=${BUILD_DATE}
# Standard OCI image labels: shown by `docker inspect` and by GitHub Container Registry
LABEL org.opencontainers.image.title="Docker Status Page collector" \
      org.opencontainers.image.description="Reads container, image, volume and network data from the Docker API and stores it in SQLite" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="https://github.com/stepaahip/docker-status-page" \
      org.opencontainers.image.licenses="MIT"

CMD ["python", "-m", "app.main"]
