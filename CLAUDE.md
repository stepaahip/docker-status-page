# CLAUDE.md — Docker Status Page

Project overview is in the README, the roadmap and progress in docs/roadmap.md (both imported
below); the rest of the documentation is in docs/. Keep this file for working rules; update
progress in docs/roadmap.md, not here.

@README.md
@docs/roadmap.md

## What this project is

Read-only, single-host Docker container monitoring dashboard.
Data path: Docker Engine API → Python collector → SQLite file → FastAPI + Jinja2 → browser.
It is a DevOps pet/portfolio project and a Python learning exercise: prefer clear,
idiomatic, well-explained code over clever or heavily abstracted solutions.

## Commands

```bash
# Collector (runs on the host during development)
cd collector
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # runtime + test dependencies (lock file)
python3 -m app.main

# After editing requirements.in / requirements-dev.in (same in frontend/)
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements.in
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements-dev.in

# Tests, lint and format (same in frontend/)
cd collector && python3 -m pytest --cov
ruff check . && ruff format . && mypy
```

- CI (`.github/workflows/ci.yml`, pushes to `main` and pull requests) fails on any ruff lint or formatting problem and
  any mypy error: run all three commands before committing. Line length is 110 (`pyproject.toml`). Ruff includes the bandit
  security rules (`S`); silence a false positive only with `# noqa: S...` plus a comment why.
- CI also fails on CRITICAL/HIGH image vulnerabilities with a fix (Trivy). Accepting one means an
  entry in `.trivyignore` with a reason and an `exp:` date, never removing the scan.

- Python 3.14 (same as the Docker images). Run modules from the service directory (`python3 -m app.<module>`).
- Default DB path: `db/data/docker_status.db`, override with `COLLECTOR_DB_PATH`.

## Architecture rules

- Three services: `docker-proxy` (HAProxy, the only one with the Docker socket; passes only
  GET/HEAD to an allow list of API paths), `collector` (only writer, reads Docker only through the
  proxy via `DOCKER_HOST`, internal `docker-api` network) and `frontend` (read-only DB access).
  SQLite has no container, no port, no network exposure.
- A feature that needs a new Docker API endpoint adds its path to `docker-proxy/haproxy.cfg` and
  to `docker-proxy/tests/smoke.sh`, and says why the endpoint is safe to read. Never allow
  non-GET/HEAD methods.
- The frontend answers only allowed host names (`TrustedHostMiddleware`, `DASHBOARD_ALLOWED_HOSTS`)
  against DNS rebinding; keep it in front of every route.
- Manual refresh: the frontend may only create/read `refresh.request` in the shared
  trigger directory (`db/trigger/`); the collector runs a pass and deletes it.
  The frontend never gets write access to the database or access to Docker.
- Container logs and inspect: the frontend writes `logs/<id>.request` in the trigger directory
  (`"kind": "inspect"` for inspect data, `"kind": "network_inspect"` + `network_id` for a
  network); the collector validates it, reads only that container's logs or inspect data (or
  that network's inspect data) and writes the result; the frontend serves it once and
  deletes it. Neither is ever stored in the DB or logged (inspect includes environment variables).
- Settings page: `.env` is the base, values saved on the page override it. The frontend writes
  `settings/<id>.request`; the collector checks the keys against an explicit allow list and the
  values with the same loader as the environment, then saves them in `ui_settings` or rejects the
  request. Infrastructure and security settings (paths, ports, allowed hosts, workers,
  `COLLECTOR_INSPECT_SHOW_SECRETS`) are never editable there.
- Collector modules have one responsibility each: `docker_client.py` (client init),
  `collector.py` (metadata + stats), `models.py` (`ContainerSnapshot` dataclass),
  `config.py` (settings/env), `db.py` (all SQLite access), `inventory.py` (images,
  volumes, networks), `logs.py` (logs and inspect on demand), `events.py` (Docker events stream), `masking.py` (hiding secret-looking
  values in driver options and inspect environment variables), `trigger.py` (manual refresh), `settings.py` (Settings page requests), `healthcheck.py`. Keep SQL inside `db.py`.
- Storage model: one latest snapshot per container ID (images: per ID, volumes: per name, networks: per ID), written with
  `INSERT ... ON CONFLICT(id) DO UPDATE`. Labels and networks stored as JSON text.
  No time-series history unless explicitly requested; the exceptions are the `events` table
  (Docker container events, retention days + 10 000 rows max) and `metrics_history` (points for the
  charts, `COLLECTOR_HISTORY_MINUTES` + 200 000 rows max). In the charts a stopped or restarted
  container is 0 (owner decision), unknown data is a gap.
- Use the `sqlite3` standard library with parameterized queries only — never build SQL
  with string formatting.
- Use the Docker SDK for Python (`docker`), not shelling out to the `docker` CLI.
- Frontend: server-rendered Jinja2 + plain CSS. No JavaScript frameworks.

## Security rules (non-negotiable)

- The dashboard is read-only: never add endpoints or code that start, stop, remove,
  exec into, or modify containers, images, networks or volumes.
- Never mount `/var/run/docker.sock` into the frontend or the collector: only `docker-proxy` has it.
  `:ro` does not make the Docker API read-only — do not describe it as a safeguard.
- No `privileged: true`, no unnecessary capabilities, run as non-root where possible.
- Owner decision (localhost-only dev tool, no auth yet): labels, bind-mount host paths,
  Compose project directory and compose file paths are rendered in full on the detail,
  labels and Compose pages (the main table does not show labels). They may also appear
  in logs, e.g. label filters and search queries in the uvicorn access log; no need to
  hide them. Container log contents and inspect data are still never stored or logged (see above);
  the one stored exception is healthcheck output (last 5 results, 1 KB each, owner decision,
  listed in SECURITY.md);
  logs are shown in full, inspect with secret-looking environment values masked by the collector
  (unmasking only if the owner sets `COLLECTOR_INSPECT_SHOW_SECRETS=true`).
  Revisit all of this before exposing the dashboard.
- Pin dependency and image versions; do not add new dependencies without saying why.
  Dependencies go into `requirements*.in`; `requirements*.txt` are generated lock files with
  hashes, never edited by hand. Base images are pinned by tag + digest, actions by commit SHA.

## Data accuracy notes

- CPU/memory are point-in-time values. CPU % may be unavailable (missing deltas) —
  handle as `None`, never as `0`.
- Memory uses raw `memory_stats.usage`; it can differ from `docker stats` (cache).
- Stopped containers have no live stats; handle missing keys defensively.

## Workflow

- Feature branches (`feature/<name>`), merged into `main` after local testing.
- Work in small, verifiable steps matching docs/roadmap.md; do not jump ahead to later items
  unless asked.
- When changing behavior, add or update tests in `collector/tests/`.
- What one service writes and the other reads (DB schema, JSON in the columns, request/result files,
  settings keys) is fixed in `contracts/` and checked by the tests of both services; change it there
  too (contracts/README.md) and never edit the generated files by hand.
- After finishing a roadmap item, update docs/roadmap.md and add the change to the
  `[Unreleased]` section of CHANGELOG.md — mark only verified items.
- Documentation: README stays short (what it is, features, quick start, links); details go to
  the matching file in docs/. Update the docs together with the behavior they describe.
- Local stack: `COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml` in `.env` builds the
  images from the checkout; docker-compose.yml alone uses the published images.
- Code, comments, commit messages and docs are in English.
- Communicate with the developer in Ukrainian.
