# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
A release is a git tag `vX.Y.Z` on `main`; its section below becomes the GitHub Release notes.

## [Unreleased]

## [1.5.0] - 2026-12-31

Short metrics history with charts, and internal quality work. Upgrade: download the new
`docker-compose.yml` (it adds the resource limits and the new setting, so changing only the image
tags is not enough) and run `docker compose up -d`. The collector adds its new table on start;
existing data is kept. The new optional settings, `COLLECTOR_HISTORY_MINUTES` and
`COLLECTOR_MEMORY_LIMIT`, are listed in `.env.example`.

### Added

- **Metrics history** on the container page: charts of CPU, memory, network and block I/O for the
  last 5, 15 or 60 minutes, drawn on the server as SVG (no JavaScript). A stopped or restarted
  container is shown as 0, missing data as a gap.
- `COLLECTOR_HISTORY_MINUTES` (default 60, at most 1440, 0 = off), also on the Settings page: how
  long the history is kept in the new `metrics_history` table.

### Changed

- Contract tests between the collector and the dashboard (`contracts/`): database schema, stored
  data, request files and settings keys are checked by the tests of both services.
- CI checks the type hints with mypy.
- The collector's `main.py` is split into smaller functions, with tests for the service loop and
  the shutdown; no change in behaviour.
- The checker images (Trivy, Hadolint, gitleaks, ZAP, Nuclei) are pinned in one place,
  `tools/Dockerfile`, and updated by Dependabot instead of by hand.
- Memory and process limits for the three containers in `docker-compose.yml`: 256 MB for the proxy
  and the dashboard, 512 MB for the collector (`COLLECTOR_MEMORY_LIMIT`), 256 processes each. **If you
  raised `COLLECTOR_LOGS_MAX_MB` above 70, raise `COLLECTOR_MEMORY_LIMIT` too.**

### Fixed

- The dashboard logs a warning when it cannot read the database (e.g. it stayed locked); before,
  this looked exactly like "No data yet", with nothing in the log.

## [1.4.0] - 2026-12-17

### Added

- Network and block I/O and processes (PIDs) per container: totals since start, as in
  `docker stats`, on the container page (Resources) and in `/metrics`
  (`docker_status_container_network_receive_bytes_total`, `..._transmit_bytes_total`,
  `..._block_read_bytes_total`, `..._block_write_bytes_total`, `docker_status_container_pids`,
  `..._pids_limit`). Read from the stats call the collector already makes: no new Docker API access.

### Security

- CI checks more: every commit for secrets (gitleaks) and the Dockerfiles (Hadolint).
- Release candidates are checked with `scripts/rc-checks.sh` before the final release: a separate
  copy of the stack, container hardening checks from the inside, an OWASP ZAP baseline scan and a
  Nuclei scan.
- The collector and frontend images have no setuid/setgid programs any more (`su`, `mount`,
  `passwd`, ... from the base image), and all three images set a numeric user (`USER 10001:10001`,
  `USER 99:99`), so a runtime can check "not root" without reading the image.
- Browser security headers on every dashboard response, found missing by an OWASP ZAP baseline
  scan: Content-Security-Policy (own resources only), `X-Frame-Options: DENY` and
  `frame-ancestors 'none'` against clickjacking, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: same-origin`, `Permissions-Policy`, cross-origin isolation headers, and
  `Cache-Control: no-store` for pages, logs and inspect data.

### Fixed

- Events page: long event details (e.g. the meaning of exit code 137) and image names wrap inside
  fixed-width columns instead of widening the table and adding a horizontal scrollbar.

## [1.3.0] - 2026-12-14

Settings page, colour themes, Docker events and healthcheck output. Upgrade: download the new
`docker-compose.yml` (or change the three image tags to `1.3.0`) and run `docker compose up -d`.
The collector adds its new tables on start; existing data is kept. A new optional setting,
`COLLECTOR_EVENTS_RETENTION_DAYS`, is listed in `.env.example`.

This is the first release from the recreated repository: the tags and GitHub Releases of 1.0.0 –
1.2.1 are no longer available (their images stay on GHCR).

### Added

- **Settings page** (`/settings`, **Settings** button in the header): collection interval, log
  level, disk usage collection and interval, log size cap, auto-refresh, stale warning and theme can
  be changed in the browser without a restart. `.env` stays the base; saved values override it and
  can be reset. The collector validates and stores them (the dashboard still never writes the
  database) and logs every change; saved values that no longer fit are ignored at start with an
  error on the page instead of a crash.
- **Docker events:** an **Events** tab with a timeline of what happened to containers (created,
  started, health changes, killed with the signal, exited with the exit code, OOM, restarted,
  removed), filterable by container, type and period; "Recent events" on the container page;
  `docker_status_container_events_last_hour{action}` in `/metrics`. The collector streams them
  in a separate thread and keeps them for `COLLECTOR_EVENTS_RETENTION_DAYS` (7, editable on the
  Settings page), at most 10 000. The Docker API proxy now allows `GET /events`.
- **Healthcheck output:** the container page lists the last 5 healthcheck results with their
  output (up to 1 KB each); "Needs attention" shows how many checks failed in a row and the first
  line of the last output of an unhealthy container. The output is stored in the database (see
  SECURITY.md).
- **↑ Top** button on long pages, shown after scrolling down.
- Colour theme setting `DASHBOARD_THEME`: `light` (default), `dark` or `system` (follows the
  browser / OS setting, which was the only behaviour before).
- Footer on every page (About, GitHub, version and commit, license) and an **About** page with
  the version, build information and documentation links.

### Fixed

- Timestamps with nanoseconds and a UTC offset other than `Z` (Docker uses them for healthcheck
  results) were read as UTC, so ages were off by the offset.

- After an upgrade, browsers no longer keep using the old CSS and JavaScript from their cache:
  the file URLs change with the file contents.

### Changed

- Dependencies: Python 3.14.11 base image, FastAPI 0.168.0.
- `COLLECTOR_LOG_LEVEL` is validated: an unknown level stops the collector at start-up with a
  message that lists the allowed levels.
- The collector healthcheck uses the current collection interval (also when changed on the
  Settings page).
- The version in the header moved to its own line above the buttons.

## [1.2.1] - 2026-12-14

Security and dependency update; no functional changes. Upgrade: download the new
`docker-compose.yml` (or change the three image tags to `1.2.1`) and run `docker compose up -d`.

### Changed

- Dependencies: FastAPI 0.167.0, uvicorn 0.56.0, rebuilt HAProxy 3.4.9 base image.

### Security

- The collector and frontend images install Debian security updates at build time
  (`apt-get upgrade`), like the proxy image does for Alpine. This fixes a glibc privilege
  escalation (CVE-2026-136270) and the OpenSSL and zstd findings that were accepted in
  `.trivyignore` until the official Python image is rebuilt; `.trivyignore` is empty again.

## [1.2.0] - 2026-12-06

### Added

- **Restricted Docker API proxy** (`docker-proxy` service, image
  `ghcr.io/stepaahip/docker-status-page/docker-proxy`): HAProxy on the official Alpine image with
  an allow list. It is now the only container with the Docker socket and passes only the `GET` /
  `HEAD` requests the collector uses; start, stop, exec, delete, builds, container file access,
  `/info`, `/events` and everything else get `403` and are logged.
- CI: smoke test of the proxy against a fake Docker socket; the proxy image is scanned by Trivy,
  released for amd64 and arm64, signed with cosign and carries an SBOM like the other images.

### Changed

- The collector no longer mounts the Docker socket and no longer needs the socket's group: it
  reaches Docker through the proxy (`DOCKER_HOST=tcp://docker-proxy:2375`) on the new internal
  network `docker-api`, which has no internet access. `DOCKER_GID` is now used by the proxy.
  Upgrade: download the new `docker-compose.yml`; `.env` stays the same.

### Security

- Even a compromised collector can no longer change anything in Docker: the socket, which gives
  root-level control over the host, is behind a read-only allow list.

## [1.1.0] - 2026-12-05

### Added

- Inspect page: secret-looking environment variable values (`PASSWORD`, `TOKEN`, `KEY`, `SECRET`,
  `AUTH`, … in the name, passwords in URLs) are hidden by the collector; the page shows how many.
  `COLLECTOR_INSPECT_SHOW_SECRETS=true` adds a **Show values** button that loads them unmasked.
- `DASHBOARD_ALLOWED_HOSTS` setting for the host names the dashboard answers to.

### Changed

- Volume and network driver options whose names contain `AUTH` or `PRIVATE` are masked too (same
  rules as for environment values).

### Security

- Protection against DNS rebinding: the dashboard answers only requests addressed to an allowed
  host name (by default `127.0.0.1`, `localhost`, `[::1]`). Before, a malicious website could read
  logs and inspect data through the user's browser by pointing its own domain at `127.0.0.1`.

## [1.0.0] - 2026-12-04

First public release.

### Added

- **Collector** service: reads containers, images, volumes and networks from the Docker Engine API
  (in parallel, every 30 s) and keeps the latest state in SQLite; survives Docker outages and
  stops gracefully.
- **Dashboard** (FastAPI + Jinja2, no JavaScript framework): container table with search, quick
  filters, sorting and a "Needs attention" block (unhealthy, crashed, OOM-killed, restart loops).
- Container details: state, health, exit code explained, resources, published ports, networks
  with IP and MAC addresses, mounts, labels.
- Container logs (last 100 / 500 / 1000 lines or all, size-capped) and full `docker inspect`
  JSON on demand, in a separate tab; never stored.
- Docker Compose projects page: projects found by their labels, services, state, paths and
  copyable `docker compose` commands.
- Images page: usage, dangling images named from their digest, sizes and real disk usage,
  copyable remove commands.
- Volumes page: usage, anonymous volumes, sizes (`docker system df`), masked credential
  options, copyable remove commands.
- Networks page: all networks with subnets, gateways, address ranges and usage, connected
  containers with their IPs, network inspect, copyable remove commands.
- Labels index and filters by label and network.
- Manual **Refresh** button that triggers an immediate collector pass.
- Prometheus `/metrics` endpoint: containers, images, volumes, networks, Compose projects,
  data freshness and `docker_status_build_info`.
- Application version in the page header, in `/metrics` and in OCI image labels.
- Docker Compose deployment with health checks, log rotation and persistent volumes.
- Images for `linux/amd64` and `linux/arm64` in GitHub Container Registry
  (`ghcr.io/stepaahip/docker-status-page/collector`, `…/frontend`); `docker-compose.dev.yml` for
  local builds.
- Every GitHub Release has `docker-compose.yml` and `env.example` attached, so the dashboard can
  be installed without cloning the repository.
- Documentation in `docs/`: installation and configuration, dashboard, metrics, architecture,
  development, releasing, roadmap.

### Security

- Only the collector can access the Docker socket; it has no network. The dashboard has
  read-only database access and no endpoint that changes anything in Docker.
- Hardened containers: non-root user, read-only root filesystem, all capabilities dropped,
  `no-new-privileges`, dashboard published on `127.0.0.1` only.
- Supply chain: lock files with hashes, base images and GitHub Actions pinned by digest / commit
  SHA, weekly Dependabot updates, no `pip` in the images.
- Released images are signed with cosign (keyless, GitHub OIDC) and carry an SBOM (SPDX).
- CI: ruff (including bandit security rules), tests with coverage, SonarQube Cloud quality gate,
  Trivy image and Dockerfile scans, weekly scheduled run.
- Trivy findings are uploaded to the repository's Security tab (code scanning, SARIF).
- `SECURITY.md` with the security model and known limitations; private vulnerability reporting.

[Unreleased]: https://github.com/stepaahip/docker-status-page/compare/v1.5.0...HEAD
[1.5.0]: https://github.com/stepaahip/docker-status-page/releases/tag/v1.5.0
[1.4.0]: https://github.com/stepaahip/docker-status-page/releases/tag/v1.4.0
[1.3.0]: https://github.com/stepaahip/docker-status-page/releases/tag/v1.3.0
