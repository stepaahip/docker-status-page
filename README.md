# <img src="frontend/app/static/img/logo.svg" alt="" width="48" align="absmiddle"> Docker Status Page

[![CI](https://github.com/stepaahip/docker-status-page/actions/workflows/ci.yml/badge.svg)](https://github.com/stepaahip/docker-status-page/actions/workflows/ci.yml)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=stepaahip_docker-status-page&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=stepaahip_docker-status-page)
[![Release](https://img.shields.io/github/v/release/stepaahip/docker-status-page)](https://github.com/stepaahip/docker-status-page/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A lightweight, self-hosted, **read-only** dashboard for the Docker containers, images, volumes and
networks of one host. A small collector reads the Docker Engine API, keeps the latest state in
SQLite, and a server-rendered web page (FastAPI + Jinja2) shows it, with Prometheus metrics on the
side. Think of it as a minimal, look-but-don't-touch Portainer: no container management, no
JavaScript framework, three small containers.

![Dashboard](docs/images/dashboard.png)

## Features

**Containers**
- Table of all containers with status and health, image, CPU, memory, disk, published ports
  (as links), networks and start time; search, quick filters (running, stopped, problems) and sorting.
- **"Needs attention"** block: unhealthy, crashed (with the exit code explained), killed by OOM,
  restart loops.
- Detail page: state, resources, ports, networks with IP and MAC addresses, mounts, all labels.
- **Logs** (last 100 / 500 / 1000 lines or all, size-capped, downloadable) and the full
  **`docker inspect`** JSON on demand, in a separate tab, never stored; secret-looking environment
  values are hidden.
- Filter by label or network; an index of all labels.

**Host inventory**
- **Docker Compose projects** found by their labels: state, services, containers, networks,
  volumes, paths and ready-to-copy `docker compose` commands.
- **Images:** used / unused / dangling, sizes and real disk usage, dangling images recognised by
  their digest or as an older build.
- **Volumes:** used / unused / anonymous, sizes, which container mounts what, credentials in
  driver options masked.
- **Networks:** all networks with subnets, gateways, address ranges and usage, connected containers
  with their IPs, `docker network inspect`.
- Copyable cleanup commands (`docker rmi`, `docker volume rm`, `docker network rm`, `prune`) for
  unused objects; the dashboard itself never runs them.

**Operations**
- **Refresh** button for an immediate collection pass; auto-refresh every 30 s; stale-data warning.
- **Prometheus `/metrics`**: containers, health, resources, images, volumes, networks, Compose
  projects and data freshness, with alert examples.
- Application version in the header, in `/metrics` and in the image labels.

**Security and quality**
- **Read-only Docker API proxy:** only a small HAProxy container holds the Docker socket and passes
  just the read requests the collector needs (start, stop, exec, delete get `403`); the collector
  reaches it over an internal network without internet. The dashboard has read-only database
  access and no Docker access.
- Hardened containers: non-root, read-only filesystem, no capabilities, published on `127.0.0.1`,
  protected against DNS rebinding.
- Images for **amd64 and arm64**, built from lock files with hashes, scanned with Trivy before
  every release, **signed with cosign** and shipped with an **SBOM**; code checked by ruff, tests
  and a SonarQube quality gate.

## Quick start

Requirements: Docker Engine with the Compose plugin, Linux (amd64 or arm64). macOS and Windows with
Docker Desktop are expected to work with `DOCKER_GID=0` but are not tested.

```bash
mkdir docker-status-page && cd docker-status-page
curl -fsSLO https://github.com/stepaahip/docker-status-page/releases/latest/download/docker-compose.yml
echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)" > .env
docker compose up -d
```

Open http://127.0.0.1:8000. Only the Compose file is needed, no source code; every release has it
attached. All settings are listed in [`.env.example`](.env.example).

> **No authentication yet.** Keep the dashboard on `127.0.0.1`: it shows labels, logs and
> environment variables (inspect, secret-looking values hidden), which may contain secrets. See [SECURITY.md](SECURITY.md).

## Documentation

| Document | Content |
| --- | --- |
| [Installation and configuration](docs/configuration.md) | Platforms, settings, upgrade, what the Compose file sets up |
| [Dashboard](docs/dashboard.md) | All pages, filters, "Needs attention" rules, logs and inspect |
| [Prometheus metrics](docs/metrics.md) | Metrics, scrape config, alert ideas |
| [Architecture](docs/architecture.md) | Services, how they communicate, storage, collected data, design decisions |
| [Development](docs/development.md) | Local builds, tests, lint, dependencies, CI |
| [Releasing](docs/releasing.md) | Branch, tag and release flow; image tags |
| [Roadmap](docs/roadmap.md) | What comes next |
| [Security](SECURITY.md) | Security model, known limitations, reporting a vulnerability |
| [Changelog](CHANGELOG.md) | Changes per release |

## How this project was built

This project was designed and directed by me (a DevOps engineer) and implemented with AI assistants.

- **My part:** requirements, architecture (separate collector and read-only frontend, Docker
  socket only behind a read-only API proxy, file-based communication between them), security
  decisions and container hardening, deciding what the dashboard shows, scope and roadmap,
  reviewing every change, and testing it on a real Docker host.
- **ChatGPT:** helped shape the initial project idea, plan the architecture and the roadmap.
- **[Claude Code](https://claude.com/claude-code):** wrote most of the Python code, tests,
  templates and documentation under my direction, following the working rules in
  [CLAUDE.md](CLAUDE.md).

Every feature was developed in a feature branch, checked with automated tests and on a live Docker
host, and merged only after my review.

## License

[MIT](LICENSE)
