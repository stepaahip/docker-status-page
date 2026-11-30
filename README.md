<img src="frontend/app/static/img/logo.svg" alt="Docker Status Page logo" width="80">

# Docker Status Page

[![CI](https://github.com/stepaahip/docker-status-page/actions/workflows/ci.yml/badge.svg)](https://github.com/stepaahip/docker-status-page/actions/workflows/ci.yml)

A lightweight, self-hosted Docker container monitoring dashboard built with Python, SQLite, FastAPI, and Jinja2.

> **Project status:** Work in progress. The collector runs as a service, gathers container metadata and CPU/memory metrics in parallel, and stores the latest snapshot per container in SQLite. A read-only dashboard shows containers, Compose projects, networks, labels, images, volumes and container logs, and exports Prometheus metrics. The whole stack runs with Docker Compose.

## Contents

- [Overview](#overview)
- [Quick start (Docker Compose)](#quick-start-docker-compose)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Repository layout](#repository-layout)
- [Current progress](#current-progress)
- [Collected data](#collected-data)
- [Local development](#local-development)
  - [Prerequisites](#prerequisites)
  - [Run the collector on the host](#run-the-collector-on-the-host)
  - [Configuration](#configuration)
  - [Runtime behavior](#runtime-behavior)
  - [Run the tests](#run-the-tests)
  - [Run the dashboard](#run-the-dashboard)
  - [Prometheus metrics](#prometheus-metrics)
  - [Database](#database)
- [Security considerations](#security-considerations)
- [Roadmap](#roadmap)
- [Design decisions](#design-decisions)
- [How this project was built](#how-this-project-was-built)
- [License](#license)

## Overview

Docker Status Page is a DevOps pet project designed to provide a simple, read-only view of Docker containers running on a single Linux host. It collects container metadata and resource statistics through the Docker Engine API, stores the latest state in SQLite, and will display it in a minimal web dashboard.

The project also serves as a practical Python learning exercise and a portfolio example covering Docker, APIs, persistence, testing, security, and CI/CD.

### Goals

- Show running and stopped containers in a clean HTML table.
- Collect container identity, image, lifecycle timestamps, status, networks, mounts, labels, and Docker Compose metadata.
- Report CPU and memory utilization, with storage information planned for a later milestone.
- Persist the latest container snapshot across application restarts.
- Provide detail views and filtering by network and labels.
- Keep the stack small, understandable, and easy to run using Docker Compose.
- Practice Python development, automated tests, static analysis, and dependency vulnerability scanning.

### Non-goals for the initial release

- Replacing Portainer or providing full container management.
- Starting, stopping, deleting, or modifying containers through the dashboard.
- Supporting multiple Docker hosts or Kubernetes clusters.
- Building a complex JavaScript single-page application.
- Retaining long-term, high-resolution metrics history.

## Quick start (Docker Compose)

Requirements: Linux host with Docker Engine and the Docker Compose plugin.

```bash
git clone <repository-url> docker-status-page
cd docker-status-page
echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)" > .env   # see .env.example for more options
docker compose up -d     # pulls the released images (amd64 or arm64)
docker compose ps        # both services should become "healthy"
```

To build the images from the checkout instead (development), add `docker-compose.dev.yml`: `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build`, or set `COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml` in `.env`.

Open http://127.0.0.1:8000.

| Service (container name) | Image | Access |
| --- | --- | --- |
| `collector` (`docker-status-collector`) | `ghcr.io/stepaahip/docker-status-page/collector` | Docker socket, `data` volume (read-write), `trigger` volume, no network |
| `frontend` (`docker-status-frontend`) | `ghcr.io/stepaahip/docker-status-page/frontend` | `data` volume **read-only**, `trigger` volume, port `127.0.0.1:8000` |
| `sqlite` (optional, profile `tools`) | `alpine/sqlite` (version and digest in `docker-compose.yml`) | `data` volume read-only, no network |

Hardening applied to both application containers: non-root user (UID 10001), read-only root filesystem, all Linux capabilities dropped, `no-new-privileges`, health checks, `restart: unless-stopped`, base image `python:3.14.10-slim-trixie` pinned by digest, Python packages installed from lock files with hashes.

- **Log rotation:** each service keeps at most 3 log files of 10 MB (`json-file` driver, `max-size` / `max-file` in `docker-compose.yml`). Without limits, Docker keeps container logs forever in `/var/lib/docker/containers/`. This applies only to these two containers; to limit the logs of **all** containers on the host, set the same options in `/etc/docker/daemon.json` (`{"log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "3"}}`), restart Docker, and recreate the containers (the setting is applied when a container is created).
- **Graceful stop:** `stop_grace_period: 30s` gives the collector time to finish the current pass on `docker stop`.

- **Health checks:** the frontend answers `GET /healthz`; the collector is healthy while it has completed a successful pass within the last 3 intervals (heartbeat file in `/tmp`). If Docker becomes unreachable, the collector turns `unhealthy`.
- **Collector network:** `network_mode: none` gives the collector no network interfaces except loopback; it reaches Docker only through the mounted unix socket. The dashboard therefore lists its network as `none`.
- **Docker socket group:** the collector runs as a non-root user and gets socket access through `group_add: DOCKER_GID`. The socket's group ID differs between hosts, hence the `.env` setting.
- **Version:** shown in the top-right corner of the dashboard, in `/metrics` (`docker_status_build_info`), in the collector's start-up log line and in the images' OCI labels (`docker inspect`). It comes from the git tag: `1.0.0` for a release, e.g. `1.0.0-3-gabc1234` for later commits; a local `docker compose up --build` shows `dev` unless `APP_VERSION` is set (see `.env.example`).
- **Data:** the SQLite file lives in the named volume `docker-status-page_data` and survives `docker compose down` and image rebuilds. `docker compose down -v` deletes it (it is rebuilt on the next pass anyway).

Common commands:

```bash
docker compose logs -f collector                 # collection passes
docker compose run --rm sqlite                   # interactive SQLite shell (read-only)
docker compose run --rm sqlite -readonly /data/docker_status.db "SELECT name, status FROM containers;"
git pull && docker compose up -d                 # upgrade to a new version
docker compose down                              # stop (data volume is kept)
```

**SQLite does not need its own container.** SQLite is a library inside the Python processes, not a server: no port, no long-running service. The `sqlite` service above is only a CLI tool for manual inspection and is not started by `docker compose up`.

## Architecture

```mermaid
flowchart LR
    Engine[Docker Engine] -->|Docker API via socket| Collector[Python Collector]
    Collector -->|Read / write snapshots| DB[(SQLite file)]
    DB -->|Read-only queries| Web[FastAPI + Jinja2]
    User[Browser] -->|HTTP| Web
```

The target deployment uses **two application containers**, `collector` and `frontend`, managed by Docker Compose, plus a persistent SQLite database file. SQLite is embedded, not a network database server, so it does not need its own long-running container or exposed port.

The initial SQLite experiment used `alpine/sqlite:3.49.2` as a CLI utility container to validate bind-mounted persistence. That container is not required for the final application architecture.

## Technology stack

| Area | Technology | Rationale |
| --- | --- | --- |
| Collector | Python 3 | Practical scripting and automation language for DevOps |
| Docker integration | Docker SDK for Python (`docker`) | Supported high-level access to Docker Engine API |
| Storage | SQLite (`sqlite3`) | Lightweight, file-based storage suitable for one host |
| Web/API | FastAPI | Python-based HTTP endpoints with a small application footprint |
| Templates | Jinja2 | Server-rendered HTML without a JavaScript framework |
| Styling | HTML + CSS | Minimal, readable table-oriented UI |
| Deployment | Docker Compose | Reproducible local deployment with bind mounts and service configuration |
| Quality | pytest, ruff (incl. bandit rules), GitHub Actions, Trivy, SonarQube Cloud, Dependabot | Code quality, security checks and releases |

## Repository layout

```text
docker-status-page/
├── docker-compose.yml          # Both services, volumes, hardening, log rotation
├── .env.example                # Compose settings (copy to .env)
├── README.md
├── CHANGELOG.md                # Changes per release (Keep a Changelog)
├── SECURITY.md                 # Security model, known limitations, how to report a vulnerability
├── CLAUDE.md                   # Working rules for AI-assisted development
├── sonar-project.properties    # SonarQube Cloud analysis settings
├── .trivyignore                # Accepted vulnerabilities (reason + expiry date)
├── LICENSE
├── .github/
│   ├── workflows/ci.yml        # CI: lint, tests, coverage, SonarQube, image build and Trivy scan
│   └── dependabot.yml          # Weekly dependency update pull requests
├── collector/                  # Only writer; the only service with Docker access
│   ├── Dockerfile
│   ├── requirements.in         # Direct runtime dependencies (edited by hand)
│   ├── requirements.txt        # Generated lock file with hashes (installed in the image)
│   ├── requirements-dev.in     # + test, lint and lock tools (edited by hand)
│   ├── requirements-dev.txt    # Generated lock file (local development and CI)
│   ├── pyproject.toml          # Tool settings: ruff, pytest, coverage
│   ├── app/
│   │   ├── main.py             # Entry point: collection loop, signals, threads
│   │   ├── config.py           # Settings from environment variables
│   │   ├── docker_client.py    # Docker SDK client initialization
│   │   ├── collector.py        # Container metadata and CPU/memory stats
│   │   ├── inventory.py        # Images, volumes, networks, docker system df
│   │   ├── models.py           # Snapshot dataclasses
│   │   ├── db.py               # All SQLite access (schema, upgrades, upsert, cleanup)
│   │   ├── trigger.py          # Manual refresh requests from the dashboard
│   │   ├── logs.py             # Container logs and inspect data on demand for the dashboard
│   │   └── healthcheck.py      # Docker HEALTHCHECK: was there a recent successful pass?
│   └── tests/                  # pytest, with a fake Docker client (no Docker needed)
├── frontend/                   # Read-only dashboard (FastAPI + Jinja2)
│   ├── Dockerfile
│   ├── requirements*.in / requirements*.txt   # same scheme as the collector
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py             # FastAPI app and routers
│   │   ├── config.py           # Settings from environment variables
│   │   ├── db.py               # Read-only SQLite access
│   │   ├── state.py            # "Needs attention" rules, ports, exit codes
│   │   ├── inventory.py        # Images and volumes: usage, filters, sorting, remove commands
│   │   ├── networks.py         # Networks: container IPs, address ranges, filters, remove commands
│   │   ├── compose.py          # Docker Compose projects from container/volume labels
│   │   ├── metrics.py          # Prometheus text format
│   │   ├── trigger.py          # Manual refresh request file
│   │   ├── logs.py             # Logs/inspect request and result files shared with the collector
│   │   ├── templating.py       # Jinja2 setup and formatting filters
│   │   ├── routes/             # One module per page group
│   │   ├── templates/          # Jinja2 HTML templates
│   │   └── static/             # CSS, small plain JavaScript files, logo and favicons
│   └── tests/
└── db/                         # Created on first run on the host (ignored by Git):
    ├── data/                   #   SQLite database
    └── trigger/                #   refresh and logs request files
```

The database schema is created by the collector on start (`db.py`), and new columns are added to an existing database automatically, so no setup script is needed. With Docker Compose the data lives in named volumes instead of `db/`.

## Current progress

### Completed and verified

- [x] Created the GitHub repository and initial directory structure.
- [x] Established a feature-branch workflow (`feature/db`, `feature/collector`).
- [x] Selected SQLite for single-host persistence.
- [x] Tested `alpine/sqlite:3.49.2` with a bind mount at `./db/data:/db`.
- [x] Created test data in SQLite and confirmed it survived container recreation.
- [x] Set up a local Python environment and Docker SDK.
- [x] Connected to Docker Engine and listed running and stopped containers.
- [x] Extracted container ID, name, image, status, creation/start times, and labels.
- [x] Extracted network names, with a `HostConfig.NetworkMode` fallback when the network map is empty.
- [x] Identified Compose-managed containers using standard Compose labels.
- [x] Added a `ContainerSnapshot` dataclass and JSON serialization.
- [x] Collected CPU percentage and memory usage/limit/percentage for running containers.
- [x] Added a human-readable console summary and JSON debug output (`--json`, off by default).
- [x] Replaced silent stats errors with logged warnings; normalized Docker's zero `StartedAt` to `None`.
- [x] Added unit tests for collector helper functions (pytest).
- [x] Integrated the collector with SQLite (`config.py`, `db.py`, schema creation, upsert).
- [x] Verified repeated runs update existing rows rather than duplicating them.
- [x] Removed rows of containers deleted from Docker (after a successful full listing).
- [x] Added unit tests for database operations.
- [x] Run the collector as a service: configurable interval, graceful shutdown on SIGTERM/SIGINT.
- [x] Collect containers in parallel (thread pool, configurable worker count).
- [x] Survive Docker API failures: log, keep the database unchanged, reconnect on the next pass.

- [x] Minimal read-only dashboard: container table, last update time, stale-data warning, auto-refresh.
- [x] Dashboard tests (rendering, escaping, read-only DB access, hidden labels).
- [x] Manual Refresh button that triggers a collector pass; disabled until the pass completes.
- [x] Docker images for both services and a Compose stack with health checks, hardening and persistent volumes.
- [x] Collect mounts (bind, volume, tmpfs) and container disk usage (writable layer, total filesystem).
- [x] Container detail page, network pages, label index and label filter; navigation tabs.
- [x] Container state (health, exit code, restarts, OOM), published ports, "Needs attention" block.
- [x] Search, quick state filters, network filter and column sorting on the main table.
- [x] Prometheus `/metrics` endpoint (format checked against the exposition format rules in tests and on live output).
- [x] Search on the Networks and Labels pages (with a clear button); Metrics button in the header.
- [x] Container logs on demand (last 100 / 500 / 1000 lines or all, capped at 50 MB) in a separate tab.
- [x] Collect images and volumes (new `images` and `volumes` tables, `image_id` for containers).
- [x] Images pages (list, details, filters, links from containers).
- [x] Volumes pages (list, details, filters, links from mounts).
- [x] Dangling images named from their digest or as a likely older build; copyable remove commands for images and volumes.
- [x] Volume sizes and real image disk usage via `docker system df`, every 5 minutes.
- [x] Image and volume metrics in `/metrics`, documentation.
- [x] Docker Compose projects page: projects found by Compose labels, services, state, paths, copyable commands, metrics.
- [x] Repository cleanup: removed empty placeholders, log rotation in Compose, Docker SDK 7.2.0, comments reviewed.
- [x] Code quality: ruff lint and formatting, `pyproject.toml` per service, GitHub Actions CI with tests, coverage and image build.
- [x] Container inspect on demand: full `docker inspect` JSON in a separate tab (via the collector, not stored).
- [x] Application version (header, `/metrics`, OCI labels) from the git tag; `CHANGELOG.md`.
- [x] Security scanning in CI: Trivy (images, Dockerfiles), ruff bandit rules, SonarQube Cloud; `SECURITY.md`; no pip in the images.
- [x] Networks inventory: all networks (new `networks` table), filters, detail page with subnets, address ranges and container IPs, network inspect, IP addresses on the container page, metrics.

### In progress / not yet verified


## Collected data

| Field | Description | Status |
| --- | --- | --- |
| `id`, `name`, `image` | Container identity and image | Implemented |
| `status` | Running, exited, paused, etc. | Implemented |
| `created_at`, `started_at` | Lifecycle timestamps from Docker | Implemented |
| `labels` | Docker labels, including custom labels | Implemented |
| `networks` | Attached network names or network mode fallback | Implemented |
| `is_compose` | Whether Compose labels are present | Implemented |
| `compose_project`, `compose_service` | Compose project and service names | Implemented |
| `cpu_percent` | CPU usage calculated from Docker stats deltas | Implemented |
| `mem_usage_bytes`, `mem_limit_bytes`, `mem_percent` | Memory metrics | Implemented |
| `mounts` | Bind mounts (host path), volumes (name), tmpfs; destination and read-only flag | Implemented |
| `size_rw_bytes` | Writable layer: files created or changed by the container | Implemented (optional) |
| `size_root_fs_bytes` | Whole container filesystem incl. image layers (shared between containers using the same image) | Implemented (optional) |
| `health` | Healthcheck status: `healthy`, `unhealthy`, `starting` (empty if no healthcheck) | Implemented |
| `exit_code`, `finished_at` | Last exit code and stop time | Implemented |
| `restart_count`, `oom_killed` | Restarts by the restart policy; last stop caused by the OOM killer | Implemented |
| `ports` | Published ports: host IP, host port, container port, protocol | Implemented |
| `image_id` | Image ID (`sha256:…`), links the container to its image even after a re-tag | Implemented |
| `last_seen_at` | Last successful collector observation | Implemented |

CPU and memory values are point-in-time observations, not historical averages. CPU percentage can be unavailable if Docker does not return usable delta counters. The current memory calculation uses the Docker API's raw `memory_stats.usage` value; it may differ from the Docker CLI's displayed memory figure, which can adjust for cache. Network-mode fallback is not necessarily a complete list of attached networks.

**Images** (`images` table, one row per image ID): tags, digests, creation time, size, image labels, architecture and OS. An image without tags is *dangling*. Architecture and OS need one `inspect` call per image; an image ID is a hash of its content, so this is done only once per new image.

**Networks** (`networks` table, one row per network ID): name, driver, scope, creation time, IPv4/IPv6/internal/attachable flags, subnets (subnet, gateway, dynamic address pool, and on Docker 29+ the number of addresses in use and still free), driver options (credential-like values masked), labels, Compose project, and the endpoints of running containers (IPv4, IPv6, MAC). This needs one `docker network inspect` per network on every pass (9 networks: a few milliseconds). Stopped containers stay connected to their networks but have no address; the dashboard links containers to networks by name from the container rows.

**Volumes** (`volumes` table, one row per name): driver, scope, creation time, labels, driver options, anonymous flag (hash name or Docker's anonymous label) and Compose project. The volume's host path (`Mountpoint`) is not stored. Driver option values that look like credentials (e.g. `password=` in CIFS mount options) are masked as `***`.

**Volume sizes and real image disk usage** come from `docker system df`, measured right after the first pass and then every `COLLECTOR_DISK_USAGE_INTERVAL_SECONDS` (default 5 minutes), because Docker walks through volume contents for it (1.4 s on a test host with 103 volumes). Sizes are kept between measurements; a failed measurement is only logged. The image figure (`LayersSize`) counts shared layers once, unlike the sum of image sizes. Volumes of drivers that cannot be measured show `—`. `COLLECTOR_COLLECT_SIZE=false` turns this off too.

Which containers use an image or a volume is not stored separately; the dashboard derives it from the container rows (`image_id`, `mounts`).

Disk usage comes from one Docker API call per pass (`GET /containers/json?size=true`). Docker calculates it by scanning container layers, so it can be slow on hosts with many large containers; disable it with `COLLECTOR_COLLECT_SIZE=false`. Volume contents are not included in these sizes. For volumes, only the name is stored, not Docker's internal host path.

## Local development

### Prerequisites

- Linux host with a working Docker Engine.
- Python 3.14 (the version used in the Docker images; only needed to run the services without Docker during development).
- Access to the Docker socket.
- Docker Compose plugin for Compose-based testing and later deployment.

### Run the collector on the host

```bash
cd collector
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 -m app.main                 # run as a service: one pass every 30 s, stop with Ctrl+C
python3 -m app.main --once          # single pass, then exit (exit code 1 if it failed)
python3 -m app.main --once --json   # also print full JSON snapshots (may include sensitive labels)
COLLECTOR_LOG_LEVEL=DEBUG python3 -m app.main --once   # one summary line per container
```

The collector currently runs directly on the host for easier Python development and debugging. Each pass logs one summary line (`found`, `saved`, `failed`, `removed`, `images`, `volumes`, `networks`, `duration`).

### Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `COLLECTOR_DB_PATH` | `db/data/docker_status.db` | SQLite file path |
| `COLLECTOR_INTERVAL_SECONDS` | `30` | Pause between collection passes |
| `COLLECTOR_MAX_WORKERS` | `8` | Containers inspected in parallel |
| `COLLECTOR_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `COLLECTOR_TRIGGER_DIR` | `db/trigger` | Shared directory for manual refresh requests from the dashboard |
| `COLLECTOR_COLLECT_SIZE` | `true` | Collect container disk usage (`true`/`false`) |
| `COLLECTOR_LOGS_MAX_MB` | `50` | Size cap for container logs opened from the dashboard |
| `COLLECTOR_DISK_USAGE_INTERVAL_SECONDS` | `300` | How often volume sizes and real image disk usage are measured (`docker system df`) |

Invalid numeric values stop the collector at startup with a clear error.

### Runtime behavior

- **Parallel collection:** a one-shot stats call takes about 1-2 s per running container, so containers are inspected in a thread pool. In a local test with 7 running containers, a pass took 13.7 s with 1 worker and 1.9 s with 8 workers. Database writes stay in the main thread.
- **Graceful shutdown:** `SIGTERM` (`docker stop`) or `SIGINT` (Ctrl+C) lets the current pass finish and commit, then the collector exits.
- **Docker unavailable:** the pass is logged as failed, nothing in the database is changed, and the collector reconnects on the next pass instead of crashing.

### Run the tests

```bash
cd collector                   # the same commands work in frontend/
pip install -r requirements-dev.txt
python3 -m pytest              # tests
python3 -m pytest --cov        # tests + coverage report (lines not covered by tests)
ruff check .                   # lint: likely bugs, unused imports, import order
ruff format .                  # format the code (ruff format --check . only reports)
```

Tool settings (ruff rules, line length 110, pytest and coverage options) live in each service's `pyproject.toml`, so editors, CI and the commands above use the same rules.

**CI:** GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push to `main`, on every pull request and every Monday:

| Job | What it does |
| --- | --- |
| `collector`, `frontend` | ruff lint (including the bandit security rules `S`) and format check, tests with coverage on Python 3.14 (the version used in the images); the coverage table is shown in the run summary |
| `SonarQube Cloud` | Code analysis (bugs, code smells, security hotspots, duplication, coverage) with the coverage reports of the test jobs; fails when the quality gate "Sonar way" fails (new issues, coverage of new code below 80 %, duplication); the small plain JavaScript files are analysed but left out of the coverage figures (no JavaScript test toolchain); skipped where the `SONAR_TOKEN` secret is not available (Dependabot pull requests) |
| `Docker images build and scan` | Builds both images, scans them with [Trivy](https://trivy.dev/) and checks the Dockerfiles for misconfigurations |

**Vulnerability scanning:** Trivy fails the run on CRITICAL and HIGH vulnerabilities that already have a fix (`--ignore-unfixed`): there is something to update. Accepted exceptions go to [`.trivyignore`](.trivyignore) with a reason and an expiry date, after which they fail again. The weekly run catches vulnerabilities published after the last change; a failed scheduled run is reported by e-mail. Response policy: CRITICAL with a fix → patch release soon; HIGH with a fix → next planned release; the rest → regular Dependabot updates. The images contain no `pip`: it is removed after installing the dependencies, because the application does not need it and its bundled libraries were the main source of findings.

#### Dependencies and lock files

Each service has two kinds of requirements files:

| File | Content | Edited |
| --- | --- | --- |
| `requirements.in` | Direct runtime dependencies (`fastapi==…`, `docker==…`) | by hand |
| `requirements.txt` | **Lock file:** every package, including transitive ones, with an exact version and `sha256` hashes | generated |
| `requirements-dev.in` | Test, lint and lock tools; includes `requirements.in` | by hand |
| `requirements-dev.txt` | Lock file for development and CI | generated |

The Docker images run `pip install --require-hashes -r requirements.txt`: the same commit always installs the same packages, and pip refuses any file whose hash does not match (a replaced package on PyPI). To add or change a dependency, edit the `.in` file and regenerate the lock files with [pip-tools](https://pip-tools.readthedocs.io/) (installed by `requirements-dev.txt`):

```bash
cd collector                   # or frontend
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements.in
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements-dev.in
pip install -r requirements-dev.txt
```

Base images are pinned by tag **and** digest (`python:3.14.10-slim-trixie@sha256:…`): the tag is re-pushed with Debian security fixes, the digest names one exact image. GitHub Actions are pinned by commit SHA with the version in a comment.

**Dependabot** ([`.github/dependabot.yml`](.github/dependabot.yml)) checks every Monday and opens pull requests: Python packages (it edits the `.in` file and regenerates the lock file), base images (tag and digest; Python stays on 3.14.x), the sqlite tool image in Compose, and GitHub Actions. Minor and patch updates are grouped into one pull request per ecosystem; major updates come separately. CI runs on each pull request; merge it on GitHub when it is green, then `git pull`.

Unit tests cover the pure helper functions (CPU/memory calculation, networks, Compose detection, timestamp normalization), configuration parsing, database operations on a temporary SQLite file, images and volumes inventory, log requests, manual refresh, the health check, and full collection passes with a fake Docker client (stopped containers, unavailable stats, Docker failures, removed containers). They do not need a Docker Engine. `requirements-dev.txt` includes `requirements.txt`, so one install is enough.

### Run the dashboard

```bash
cd frontend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. All pages are server-rendered and reload themselves every 30 seconds. JavaScript is used only for small extras: the Refresh button, loading logs and the Copy buttons. Run the collector at the same time so the data stays fresh.

| Page | Content |
| --- | --- |
| `/` | "Needs attention" block and container table: status + health, image, CPU, memory, disk (writable layer), published ports (links), networks, start time |
| `/?q=…&state=…&sort=…&order=…` | Search, quick filters and sorting (see below) |
| `/?label=key`, `/?label=key=value`, `/?network=name` | Container table filtered by label or network |
| `/containers/<id>` | Details: overview, resources, networks, mounts, all labels (404 if the container was removed) |
| `/containers/<id>/logs?lines=…` | Container logs on demand (see below) |
| `/containers/<id>/inspect` | Full `docker inspect` JSON of the container, on demand (see below) |
| `/compose?q=…&state=…` | Docker Compose projects: state (running / partial / stopped / down), services, networks, volumes, project directory; search and filters |
| `/compose/<project>` | Project details: directory and compose file(s), networks, volumes, services with replicas and status, containers, copyable `docker compose` commands |
| `/networks?q=…&state=…&sort=…` | All networks: driver, subnets, gateways, connected containers with their IPs, created; filters All / With containers / Unused, search (name, subnet, IP, container, label), sorting, copyable remove commands |
| `/networks/<name>` | Network details: ID, created, settings (IPv4/IPv6, internal, attachable), subnets with gateway, usable address range and address usage, containers with IPv4/IPv6/MAC, driver options, labels |
| `/networks/<name>/inspect` | Full `docker network inspect` JSON, on demand (like container inspect) |
| `/labels?q=…` | All label keys and values, each linking to the filtered table; search by key, value or `key=value` |
| `/images?q=…&state=…&sort=…` | Images: tags, short ID, size, created, container count; filters All / In use / Unused / Dangling, search (tag, digest, ID, label, container name), sorting; summary with total and unused size |
| `/images/<id>` | Image details: ID, size, platform, tags, digests, containers created from it, image labels |
| `/volumes?q=…&state=…&sort=…` | Volumes: name, driver, created, containers mounting it (with mount path); filters All / In use / Unused / Anonymous, search, sorting, copyable remove commands |
| `/volumes/<name>` | Volume details: driver, scope, Compose project, driver options (credentials masked), mounting containers with path and mode, labels |
| `/metrics` | Prometheus metrics (text exposition format); also linked from the **Metrics ↗** button in the header |

| Variable | Default | Meaning |
| --- | --- | --- |
| `DASHBOARD_DB_PATH` | `db/data/docker_status.db` | SQLite file written by the collector |
| `DASHBOARD_REFRESH_SECONDS` | `30` | Browser auto-refresh period |
| `DASHBOARD_STALE_AFTER_SECONDS` | `90` | Show a "data is stale" warning after this age |
| `DASHBOARD_TRIGGER_DIR` | `db/trigger` | Shared directory for manual refresh requests |

#### How manual refresh works

```mermaid
sequenceDiagram
    participant B as Browser
    participant F as Frontend
    participant T as db/trigger/refresh.request
    participant C as Collector
    B->>F: POST /refresh (X-Requested-By header)
    F->>T: create file (only if no pending request)
    loop every 1 s
        C->>T: exists?
    end
    C->>C: collection pass, write SQLite
    C->>T: delete file
    loop every 1 s
        B->>F: GET /refresh/status
    end
    F-->>B: pending=false
    B->>F: reload page
```

- A plain file keeps the services decoupled: the frontend still has no Docker access and read-only database access.
- Repeated clicks do not queue extra passes: while a request is pending, new ones are ignored.
- `POST /refresh` requires the `X-Requested-By: dashboard` header, so other websites cannot trigger it from a user's browser.
- A request older than 120 s is treated as abandoned (collector down), so the button never stays disabled forever.

**Search, filters and sorting** (plain links and a GET form, no JavaScript; the URL can be bookmarked and survives auto-refresh):

- `q`: case-insensitive search in name, image, ID, status, health, Compose project/service, networks, label keys and values (`key=value` works too), ports and mounts. Several words must all match.
- `state`: quick filters `all`, `running`, `stopped`, `problems` (with counts).
- `sort`: click a column header (`name`, `status`, `cpu`, `memory`, `disk`, `started`); click again to reverse. Metrics sort biggest first by default; unknown values (e.g. CPU of a stopped container) always go last.

**Images:** "In use" means used by any container, running or stopped (Docker would not prune it either). Image sizes include layers shared with other images, so the total can be larger than the real disk usage. The container table and detail page link each container to its image.

- *Dangling* images have no tag (shown as `<untagged>`, like newer `docker image ls`): a newer build or pull took it over, and Docker does not keep the old name. To help recognise them, the page shows the repository from the image digest (pulled images), or "likely an older build of X" when a tagged image has the same command, workdir and platform, or else the image command.
- **Copyable remove commands** (the dashboard never runs them): each unused image has a **Copy** button for its `docker rmi …` command (shown on hover) (all tags are listed, because removing one tag keeps the image while other tags point to it; images used by a container have none). With the **Unused** filter the page offers `docker image prune -a`, with **Dangling** `docker image prune`; both act on the whole host, not only on the rows shown.

**Networks:** every Docker network is listed, also those no container uses ("Unused"). Built-in `bridge`, `host` and `none` are marked and never get a remove command; other unused networks get a **Copy** button for `docker network rm …`, and the **Unused** filter offers `docker network prune`. IP addresses exist only while a container runs, so stopped containers are listed without them. The container detail page shows the container's IPv4, IPv6, MAC address and gateway in each network.

**Volumes:** "Unused" means not mounted by any container, running or stopped. *Anonymous* volumes get a random 64-character name from Docker (e.g. for a `VOLUME` line in a Dockerfile or `docker run -v /path` without a name); they are easy to forget and pile up. Sizes are shown per volume and in the summary (with the measurement age), and the table can be sorted by size. Each unused volume has a **Copy** button for its `docker volume rm …` command; the **Unused** filter offers `docker volume prune -a` (all unused volumes, Docker 23+), the **Anonymous** filter `docker volume prune` (unused anonymous volumes only). Removing a volume deletes its data, and the page says so. Container detail pages link mounted volumes to their volume page.

**Compose projects:** Docker has no "stack" object; Compose puts labels on the containers and volumes it creates (`com.docker.compose.project`, `.service`, `.project.working_dir`, `.project.config_files`), and the dashboard groups by them. The compose files are not read, so services that were never created are not shown, and after `docker compose down` a project disappears (if named volumes remain, it is listed as *down*). The project directory and compose file paths are shown in full (owner decision, like bind-mount paths). The project page offers copyable `docker compose -p … ps -a`, `logs`, and, when the compose file path is known, `up -d` and `down` commands; the dashboard never runs them. Container, volume and table rows link to their project.

**"Needs attention"** lists containers that are: unhealthy, restarting, dead, killed by OOM, stopped with an exit code other than `0` or `143` (`143` = SIGTERM, a normal `docker stop`), or restarted 3+ times by their restart policy. Such rows are also marked in the table. Exit codes are explained on the detail page (e.g. `137` = SIGKILL: `docker kill`, stop timeout or out of memory).

Dashboard behavior:

- **Refresh button** (top-right): asks the collector to run a pass right away. The button stays disabled ("Collecting…") until the pass is done, then the page reloads with fresh data. It needs both services running; if the collector does not answer within 60 s, the button becomes active again with a hint.

- Opens the database with SQLite `mode=ro`: it cannot modify data even by mistake.
- Only `GET` pages; FastAPI's auto-generated API docs (`/docs`, `/openapi.json`) are disabled.
- Labels and bind-mount host paths are shown in full on the detail and labels pages (a deliberate choice for a localhost-only dashboard; labels can contain secrets, so add authentication before exposing it). The main table does not show labels. All values are HTML-escaped by Jinja2.
- Unavailable CPU/memory values are shown as `—`, not `0%`.
- Shows "No data yet" if the collector has not created the database.

Tests and lint: see [Run the tests](#run-the-tests).

#### Container logs

The detail page has **Logs** links (100 / 500 / 1000 lines / All) that open a separate tab. Nothing is loaded until one is clicked; the logs tab does not auto-refresh.

- The frontend has no Docker access, so it asks the collector through files in the shared trigger directory (`logs/<random id>.request`). The collector reads stdout + stderr with timestamps, writes the result, and the frontend serves it once and deletes it. Typical latency: under 1 s for 100 lines, about 1-2 s for several MB.
- Logs are read fresh from Docker on every load and are **never stored** in the database or written to the collector's log (only container ID, size and line count are logged). Results nobody picked up are deleted after 5 minutes.
- **All** is capped at `COLLECTOR_LOGS_MAX_MB` (50 MB): bigger logs keep only the newest part and are marked "truncated". The browser can be slow with tens of MB; use **Download .txt** to save what was loaded (also useful before a container is removed, because Docker deletes logs with the container).
- The collector validates every request (container ID format, allowed line counts); a request cannot make it do anything except read one container's logs. At most 5 requests can wait at a time.
- Logs can contain secrets: anyone who can open the dashboard can read them. Same caveat as labels: add authentication before exposing the dashboard.
- Containers with a logging driver that Docker cannot read back (e.g. `none`) show Docker's error message.

#### Container inspect

The detail page also has a **Container inspect (new tab)** link: the full `docker inspect` output of the container as pretty-printed JSON, with **Reload**, **Wrap lines** and **Download .json**.

- Same path as the logs: a request file with `"kind": "inspect"` in the trigger directory, the collector reads the inspect data of that one container and writes the result, the frontend serves it once and deletes it. Nothing is stored in the database; the collector logs only the container ID and size.
- Inspect data includes the container's **environment variables**, which often hold passwords and tokens: anyone who can open the dashboard can read them. Same caveat as labels and logs.

### Prometheus metrics

`GET /metrics` exposes the latest snapshot in the Prometheus text format (no extra dependency; built by `frontend/app/metrics.py`).

| Metric | Meaning |
| --- | --- |
| `docker_status_build_info{version,revision}` | Dashboard version and git commit, value always `1` |
| `docker_status_data_available` | `1` if the collector database has data |
| `docker_status_last_pass_timestamp_seconds`, `docker_status_data_age_seconds` | Freshness of the data (alert if the collector stops) |
| `docker_status_containers{status}` | Number of containers per status |
| `docker_status_containers_needing_attention` | Same rules as the "Needs attention" block |
| `docker_status_container_info{name,id,image,compose_project,compose_service}` | Metadata, value always `1` |
| `docker_status_container_running`, `_needs_attention`, `_oom_killed` | `0`/`1` per container |
| `docker_status_container_health_status{health}` | One series per health state (only containers with a healthcheck) |
| `docker_status_container_cpu_percent`, `_memory_usage_bytes`, `_memory_limit_bytes` | Point-in-time resource usage |
| `docker_status_container_disk_rw_bytes`, `_disk_root_fs_bytes` | Disk usage (if collected) |
| `docker_status_container_restart_count`, `_exit_code` | State details |
| `docker_status_container_started_timestamp_seconds`, `_created_timestamp_seconds` | Lifecycle times |
| `docker_status_images`, `_images_unused`, `_images_dangling` | Number of images (all / not used by any container / untagged) |
| `docker_status_images_size_bytes`, `_images_unused_size_bytes`, `_images_dangling_size_bytes` | Sums of image sizes (shared layers counted per image) |
| `docker_status_images_disk_usage_bytes` | Real disk usage of all images, shared layers counted once (`docker system df`) |
| `docker_status_volumes`, `_volumes_unused`, `_volumes_anonymous` | Number of volumes |
| `docker_status_volumes_size_bytes`, `_volumes_unused_size_bytes` | Sums of measured volume sizes |
| `docker_status_volume_size_bytes{name}` | Measured size of each volume |
| `docker_status_networks`, `_networks_unused` | Number of networks (all / no container connected, built-in ones included) |
| `docker_status_compose_projects` | Number of Compose projects |
| `docker_status_compose_project_containers{project}`, `_containers_running{project}` | Containers per Compose project (all / running) |
| `docker_status_disk_usage_measured_timestamp_seconds` | When sizes were last measured (every `COLLECTOR_DISK_USAGE_INTERVAL_SECONDS`) |

- Per-container series use only `name` and a 12-character `id` as labels; Docker labels are not exported (cardinality and possible secrets).
- Images are exported only as totals (tags change often); volumes also get one size series per volume name, so a growing volume can be alerted on.
- Unknown values (e.g. CPU of a stopped container) are omitted, not reported as `0`.
- Metrics are built from the database on every request, so they are as fresh as the last collector pass (every `COLLECTOR_INTERVAL_SECONDS`, default 30 s, or after a manual Refresh). A scrape interval equal to `COLLECTOR_INTERVAL_SECONDS` is enough.

Example scrape config (Prometheus on the same host; the dashboard listens on `127.0.0.1:8000`):

```yaml
scrape_configs:
  - job_name: docker-status-page
    scrape_interval: 30s
    static_configs:
      - targets: ["127.0.0.1:8000"]
```

Example alert ideas: `docker_status_data_age_seconds > 120` (collector down), `docker_status_container_needs_attention == 1`, `docker_status_container_health_status{health="unhealthy"} == 1`, `docker_status_images_unused_size_bytes > 20e9` (time to prune), `delta(docker_status_volume_size_bytes[1d]) > 5e9` (a volume grows fast), `docker_status_compose_project_containers_running < docker_status_compose_project_containers` (a stack is not fully up).

### Database

Each collector run writes to `db/data/docker_status.db` by default; override it with `COLLECTOR_DB_PATH`. The schema is created automatically on start.

- One row per container ID in the `containers` table, refreshed with `INSERT ... ON CONFLICT(id) DO UPDATE`; the same model for `images` (by ID), `volumes` (by name) and `networks` (by ID).
- Schema upgrades: columns added in later versions are created with `ALTER TABLE ... ADD COLUMN` on collector start, so existing databases keep their data.
- Labels and networks are stored as JSON text; unavailable metrics are stored as `NULL`, never `0`.
- All containers seen in a run get the same `last_seen_at`. After a successful listing, rows with an older `last_seen_at` (containers removed from Docker) are deleted.
- If the Docker listing fails, nothing is deleted. If one container's snapshot fails, its previous row is kept.
- A run is a single transaction: either all changes are committed or none.

Inspect the data:

```bash
sqlite3 db/data/docker_status.db 'SELECT name, status, cpu_percent, last_seen_at FROM containers;'
```

## Security considerations

See also [SECURITY.md](SECURITY.md): security model, known limitations and how to report a vulnerability.

**Docker socket access is highly privileged.** Mounting `/var/run/docker.sock` into a container can effectively provide host-level control, even if the mount is declared `:ro`. A read-only bind mount does **not** make the Docker API read-only.

Implemented safeguards:

- The dashboard is read-only: no container management endpoints; the only `POST` requests ask the collector for an extra read pass or for a container's logs.
- Only the collector gets the Docker socket; the frontend has no socket and a read-only database mount.
- SQLite is a file in a volume, never exposed over the network.
- Non-root users, read-only root filesystems, all capabilities dropped, `no-new-privileges`, no `privileged: true`.
- The collector container has no network at all (`network_mode: none`).
- The dashboard is published on `127.0.0.1` only by default.

Still required before exposing the dashboard beyond a trusted environment:

- Add authentication (e.g. a reverse proxy with auth and TLS); the dashboard has none.
- Labels, container logs and inspect data (including environment variables) are displayed in full; if containers carry secrets in labels or environment variables, or print them to logs, they are visible to anyone who can open the dashboard.
- Treat labels, mount paths, environment-derived metadata, and Docker API responses as potentially sensitive. They are shown in full in the UI, and label filters and search queries appear in the frontend access log (`docker compose logs frontend`).
- Pin and regularly review dependencies and container image versions.
- Keep the CI scans green: Trivy (images), ruff bandit rules and SonarQube Cloud (code).

For stronger isolation in a future version, evaluate a tightly restricted Docker API proxy or a host-side collector with a narrower trust boundary. This is a security improvement, not a claim that mounting `docker.sock:ro` is sufficient.

## Roadmap

### Phase 1 - Foundation and local collector

- [x] Repository structure and basic Git workflow.
- [x] SQLite persistence proof of concept.
- [x] Docker SDK connectivity and container enumeration.
- [x] Container metadata, networks, labels, and Compose detection.
- [x] CPU and RAM snapshots.
- [x] Console and JSON output.

### Phase 2 - SQLite integration

- [x] Define and initialize the database schema.
- [x] Persist container snapshots using upsert.
- [x] Track `last_seen_at` and define behavior for deleted containers.
- [x] Add unit tests for serialization and database operations.

### Phase 3 - Complete collector

- [x] Collect bind mounts and named volumes.
- [x] Collect storage-related information with clearly defined metrics.
- [x] Add configurable polling interval and graceful shutdown.
- [x] Collect containers in parallel.
- [x] Add logging, error handling, and retry on the next pass.
- [x] Test stopped containers, unavailable stats, and Docker API failures.

### Phase 4 - Web dashboard

- [x] Build FastAPI endpoints and Jinja2 templates.
- [x] Display a responsive, minimal container table.
- [x] Add container details, network pages, and label-based filtering.
- [x] Display last update time and stale-data indicators.
- [x] Add basic UI tests.

### Phase 5 - Containerization and deployment

- [x] Build collector and frontend images.
- [x] Run the full stack with Docker Compose.
- [x] Share SQLite storage safely between the writer and reader.
- [x] Configure health checks, restart policies, and environment variables.
- [x] Document installation, configuration, and upgrade procedures.

### Phase 6 - Quality, security, releases

Each step is discussed before it starts. The first public release is `v1.0.0`.

**6.1 Code quality and CI**
- [x] `pyproject.toml` per service as the single place for tool settings (ruff, pytest, coverage).
- [x] Python linting and formatting with ruff.
- [x] GitHub Actions CI: tests and lint on every push and pull request; test coverage report.

**6.2 Dependency pinning**
- [x] Lock files with exact versions of all dependencies, including transitive ones, with hashes (pip-tools).
- [x] Dependabot for Python packages, base images and GitHub Actions (weekly, minor/patch grouped).
- [x] Pin base images by digest; pin GitHub Actions by commit SHA.

**6.3 Security scanning**
- [x] Scan container images and dependencies for known vulnerabilities (Trivy) in CI, after the image build; only vulnerabilities with an available fix fail the run (`--ignore-unfixed`), accepted exceptions go to `.trivyignore` with a reason and an expiry date. Dockerfiles are checked for misconfigurations (`trivy config`).
- [ ] Weekly scheduled CI run (Mondays) with the Trivy scan (new CVEs appear without code changes); after 6.5 it can scan the published images instead.
- [x] Response policy: CRITICAL with a fix → patch release soon; HIGH with a fix → next planned release; the rest → regular Dependabot updates.
- [x] Security lint rules in ruff (bandit, `S`).
- [x] Static code analysis (SonarQube Cloud): quality gate "Sonar way"; first analysis passed (87% coverage, 0% duplication), findings fixed or accepted with a reason. The gate is blocking: CI fails when it fails (`sonar.qualitygate.wait`).
- [x] Document security limitations (`SECURITY.md`).

**6.4 Version and branding**
- [x] Application version from the git tag, shown in the dashboard header (top right), in `/metrics` (`docker_status_build_info`), in the collector log and in image labels (OCI).
- [x] Own logo next to the "Docker Status Page" title and as the browser tab icon (favicon).
- [x] `CHANGELOG.md` (Keep a Changelog format); the `Unreleased` section becomes `1.0.0` in 6.5.

**6.5 Release workflow**
- [ ] Release = Git tag `vX.Y.Z` on `main` (no release branches), separate `release.yml` that reuses `ci.yml`: tests → build → Trivy scan → only then publishes both images to GitHub Container Registry (`1.0.0`, `1.0`, `latest`) and creates a GitHub Release from `CHANGELOG.md`.
- [ ] `docker-compose.yml` uses published images (`image: ghcr.io/...:<version>`); building locally stays possible for development.
- [ ] Diagram of the branch, tag and release flow in the README.
- [ ] Publish `v1.0.0` with usage examples.
- [ ] When the repository becomes public: protect `main` (merge only with green CI; branch protection is not available for private repositories on the free plan), enable private vulnerability reporting (referenced in `SECURITY.md`), upload Trivy results to the Security tab (SARIF).

**6.6 For discussion later**
- [ ] SBOM (list of everything inside an image) and image signing with cosign (free, keyless via GitHub).

## Design decisions

**SQLite instead of PostgreSQL:** The initial target is one Docker host with modest metadata volume. SQLite avoids running and maintaining a database server. PostgreSQL can be reconsidered if concurrent writes, multi-host collection, or larger historical datasets become requirements.

**Python collector:** Python is widely used for infrastructure automation and offers an accessible Docker SDK. Local host execution is intentional during development; containerization follows after the core collector is stable.

**FastAPI + Jinja2 instead of React/Vue:** A server-rendered table is sufficient for the initial user experience. This reduces frontend complexity and keeps the project primarily Python-based while still allowing HTTP API endpoints.

**Latest-state snapshots first:** An upsert-based table is easier to build and operate than a time-series store. Historical metrics can be introduced later if there is a clear use case.

**Incremental delivery:** Each feature is developed and tested separately before being merged into `main`. CI and more advanced operational features are deferred until the basic data path works end to end.

## How this project was built

This project was designed and directed by me (a DevOps engineer) and implemented with AI assistants.

- **My part:** requirements, architecture (separate collector and read-only frontend, Docker socket only in the collector, file-based communication between them), security decisions and container hardening, deciding what the dashboard shows, scope and roadmap, reviewing every change, and testing it on a real Docker host.
- **ChatGPT:** helped shape the initial project idea, plan the architecture and the roadmap.
- **[Claude Code](https://claude.com/claude-code):** wrote most of the Python code, tests, templates and documentation under my direction, following the working rules in [CLAUDE.md](CLAUDE.md).

Every feature was developed in a feature branch, checked with automated tests and on a live Docker host, and merged only after my review.

## License

See [LICENSE](LICENSE) for the repository's license terms.
