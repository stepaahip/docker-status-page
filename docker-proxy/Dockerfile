# Docker API proxy: the official HAProxy image with our read-only configuration.
# Alpine variant: small, few packages (fewer vulnerabilities to scan). Tag for people, digest for
# the exact image; Dependabot updates both (on the 3.4 LTS branch, see .github/dependabot.yml).
FROM haproxy:3.4.9-alpine@sha256:ffa84b4c5b27c1d120340a90d2c1f4aa67c0fe4751903863d7253ef6249d4947

# Alpine security fixes published after the base image was built (e.g. busybox); the official
# image is rebuilt less often than Alpine ships fixes. The base image switches to root for this.
USER root
RUN apk upgrade --no-cache

# Owned by root and read-only for the haproxy user: the configuration cannot be changed at runtime
COPY haproxy.cfg /usr/local/etc/haproxy/haproxy.cfg

# Back to the base image's non-root user "haproxy" (UID 99). Docker socket access is granted at runtime with `group_add` (the socket's
# group ID differs between hosts).
USER haproxy

# Check the configuration while building: a broken file fails the build, not the deployment
RUN haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg

# Healthy while the proxy answers and Docker answers through it (/_ping is an allowed path)
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "-T", "3", "http://127.0.0.1:2375/_ping"]

# Version information, as in the other images (see collector/Dockerfile)
ARG APP_VERSION=dev
ARG GIT_COMMIT=""
ARG BUILD_DATE=""
LABEL org.opencontainers.image.title="Docker Status Page Docker API proxy" \
      org.opencontainers.image.description="HAProxy that passes only read-only Docker API requests from the collector to the Docker socket" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="https://github.com/stepaahip/docker-status-page" \
      org.opencontainers.image.licenses="MIT"
