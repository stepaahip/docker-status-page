# Frontend: read-only dashboard (FastAPI + Jinja2).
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

# Same UID/GID as the collector image (shared trigger volume)
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data /trigger \
    && chown app:app /data /trigger \
    # No setuid/setgid programs (su, mount, passwd, ... from the base image): nothing in the
    # image can gain other rights, even without no-new-privileges at runtime
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
# Numeric, so a runtime can check "not root" without reading the image's /etc/passwd
USER 10001:10001

ENV DASHBOARD_DB_PATH=/data/docker_status.db \
    DASHBOARD_TRIGGER_DIR=/trigger

EXPOSE 8000

# The slim image has no curl, so the check uses Python's standard library
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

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
LABEL org.opencontainers.image.title="Docker Status Page dashboard" \
      org.opencontainers.image.description="Read-only web dashboard and Prometheus metrics for the data collected by the collector" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="https://github.com/stepaahip/docker-status-page" \
      org.opencontainers.image.licenses="MIT"

# 0.0.0.0 inside the container is needed for port publishing to work;
# docker-compose.yml publishes it on the host's 127.0.0.1 by default
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
