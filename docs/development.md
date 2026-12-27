# Development

Rules for code changes (also for AI assistants) are in [CLAUDE.md](../CLAUDE.md). Work happens in
`feature/<name>` branches that are merged into `main` after tests and a check on a live Docker host.

## Repository layout

```text
docker-status-page/
├── docker-compose.yml          # All services from the published images: volumes, networks, hardening, log rotation
├── docker-compose.dev.yml      # Development: build the images from this checkout
├── .env.example                # Settings (copy to .env)
├── README.md, CHANGELOG.md, SECURITY.md, LICENSE
├── CLAUDE.md                   # Working rules for AI-assisted development
├── sonar-project.properties    # SonarQube Cloud analysis settings
├── .trivyignore                # Accepted vulnerabilities (reason + expiry date)
├── .github/
│   ├── workflows/ci.yml        # CI: lint, tests, coverage, SonarQube, image build and Trivy scan
│   ├── workflows/release.yml   # Release on a version tag: signed images to GHCR, GitHub Release
│   └── dependabot.yml          # Weekly dependency update pull requests
├── docs/                       # This documentation
├── contracts/                  # What the collector and the dashboard rely on, checked by the tests of both
├── tools/                      # Pinned images of the checkers (Trivy, Hadolint, gitleaks, ZAP, Nuclei)
├── scripts/
│   ├── rc-checks.sh            # Security checks of a release candidate (docs/releasing.md)
│   └── rc-checks/              # Its in-container probe and the accepted ZAP findings
├── docker-proxy/               # Docker API proxy (HAProxy): the only service with the Docker socket
│   ├── Dockerfile
│   ├── haproxy.cfg             # Allow list: read-only requests the collector needs
│   └── tests/smoke.sh          # Allowed paths pass, everything else 403 (fake Docker socket)
├── collector/                  # Only writer; reads Docker through the proxy
│   ├── Dockerfile
│   ├── requirements*.in        # Direct dependencies (edited by hand)
│   ├── requirements*.txt       # Generated lock files with hashes
│   ├── pyproject.toml          # Tool settings: ruff, pytest, coverage
│   ├── app/
│   │   ├── main.py             # Entry point: collection loop, signals, threads
│   │   ├── config.py           # Settings from environment variables, version
│   │   ├── docker_client.py    # Docker SDK client initialization
│   │   ├── collector.py        # Container metadata and CPU/memory stats
│   │   ├── inventory.py        # Images, volumes, networks, docker system df
│   │   ├── models.py           # Snapshot dataclasses
│   │   ├── db.py               # All SQLite access (schema, upgrades, upsert, cleanup)
│   │   ├── trigger.py          # Manual refresh requests
│   │   ├── settings.py         # Settings page requests: validate, save, apply, publish status
│   │   ├── logs.py             # Logs and inspect data on demand
│   │   ├── events.py           # Docker events stream into the events table (own thread)
│   │   ├── masking.py          # Hides secret-looking values (driver options, inspect environment)
│   │   └── healthcheck.py      # Docker HEALTHCHECK: was there a recent successful pass?
│   └── tests/                  # pytest with a fake Docker client (no Docker needed)
└── frontend/                   # Read-only dashboard (FastAPI + Jinja2), same file scheme
    ├── app/
    │   ├── main.py             # FastAPI app and routers
    │   ├── config.py           # Settings from environment variables, version
    │   ├── db.py               # Read-only SQLite access
    │   ├── state.py            # "Needs attention" rules, ports, exit codes
    │   ├── inventory.py        # Images and volumes: usage, filters, sorting, remove commands
    │   ├── networks.py         # Networks: container IPs, address ranges, filters, remove commands
    │   ├── compose.py          # Docker Compose projects from labels
    │   ├── metrics.py          # Prometheus text format
    │   ├── trigger.py, logs.py # Request files shared with the collector
    │   ├── events.py           # Event descriptions, periods, signal names
    │   ├── settings.py         # Settings page fields, saved dashboard values, settings requests
    │   ├── templating.py       # Jinja2 setup and formatting filters
    │   ├── security_headers.py # CSP, anti-clickjacking and no-store headers on every response
    │   ├── routes/             # One module per page group
    │   ├── templates/          # Jinja2 HTML templates
    │   └── static/             # CSS, small plain JavaScript files, logo and favicons
    └── tests/
```

## Build and run the stack locally

```bash
echo "COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml" >> .env   # once
docker compose up -d --build
```

The images get local names (`docker-status-page-collector:local`), so a local build never
overwrites a released image. They show the version `dev`; to see a real one:

```bash
APP_VERSION=$(git describe --tags --always --dirty | sed 's/^v//') \
GIT_COMMIT=$(git rev-parse --short HEAD) BUILD_DATE=$(date -u +%FT%TZ) \
docker compose up -d --build
```

## Run the services without Docker

Python 3.14 (the version in the images). Outside Docker the services use `db/data/` and
`db/trigger/` in the repository (ignored by Git, created automatically).

```bash
cd collector
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python3 -m app.main                 # one pass every 30 s, stop with Ctrl+C
python3 -m app.main --once          # single pass, then exit (exit code 1 if it failed)
python3 -m app.main --once --json   # also print the full JSON snapshots
COLLECTOR_LOG_LEVEL=DEBUG python3 -m app.main --once   # one summary line per container

cd ../frontend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Each pass logs one summary line (`found`, `saved`, `failed`, `removed`, `images`, `volumes`,
`networks`, `duration`). Inspect the data with
`sqlite3 db/data/docker_status.db 'SELECT name, status, cpu_percent, last_seen_at FROM containers;'`.

## Tests and lint

```bash
cd collector                   # the same commands work in frontend/
python3 -m pytest              # tests
python3 -m pytest --cov        # tests + coverage report
ruff check .                   # lint, including the bandit security rules (S)
ruff format .                  # format (ruff format --check . only reports)
mypy                           # type hints of app/ (settings in pyproject.toml)
```

Tool settings (ruff rules, line length 110, mypy, pytest and coverage options) live in each service's
`pyproject.toml`, so editors, CI and these commands use the same rules.

The proxy has its own smoke test: `docker-proxy/tests/smoke.sh` (needs Docker, curl and python3)
starts the proxy image in front of a fake Docker socket and checks that the collector's requests
pass and changes, risky reads and path tricks get `403`. Run it after changing `haproxy.cfg`:
`docker compose build docker-proxy && docker-proxy/tests/smoke.sh`.

The checks CI runs on the Dockerfiles and the git history work locally too (images from
`tools/Dockerfile`):

```bash
docker run --rm -i "$(tools/image.sh hadolint)" hadolint - < collector/Dockerfile
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/repo:ro" "$(tools/image.sh gitleaks)" \
  git /repo --redact --no-banner
```

Heavier checks against a running stack (container hardening, OWASP ZAP, Nuclei) are not part of
CI: `scripts/rc-checks.sh` runs them on images built from the checkout, in a separate Compose
project on port 8001, and they are required for every release candidate
([Releasing](releasing.md#release-candidate-and-checks)).

The Python tests need no Docker Engine: the collector is tested with a fake Docker client (full passes,
stopped containers, unavailable stats, Docker failures, removed objects, request files), the
dashboard with a temporary SQLite file shaped like the collector's (pages, filters, escaping,
read-only access, metrics format).

The two services share no code, so [`contracts/`](../contracts/README.md) holds what they rely on:
the database schema, sample rows, request and result files, settings keys. The tests of both
services check themselves against these files. After changing the schema or the stored data:
`cd collector && UPDATE_CONTRACTS=1 python3 -m pytest tests/test_contracts.py`, then look at the
diff and adapt the dashboard.

## Dependencies and lock files

| File | Content | Edited |
| --- | --- | --- |
| `requirements.in` | Direct runtime dependencies (`fastapi==…`, `docker==…`) | by hand |
| `requirements.txt` | **Lock file:** every package, including transitive ones, with an exact version and `sha256` hashes | generated |
| `requirements-dev.in` | Test, lint and lock tools; includes `requirements.in` | by hand |
| `requirements-dev.txt` | Lock file for development and CI | generated |

The images run `pip install --require-hashes -r requirements.txt`: the same commit always installs
the same packages, and pip refuses any file whose hash does not match. To change a dependency, edit
the `.in` file and regenerate the lock files with [pip-tools](https://pip-tools.readthedocs.io/):

```bash
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements.in
pip-compile --allow-unsafe --generate-hashes --strip-extras requirements-dev.in
pip install -r requirements-dev.txt
```

Base images are pinned by tag **and** digest (the tag is re-pushed with Debian security fixes, the
digest names one exact image); GitHub Actions are pinned by commit SHA with the version in a comment.

**Dependabot** ([`dependabot.yml`](../.github/dependabot.yml)) checks every Monday and opens pull
requests for Python packages (it regenerates the lock files), base images, the checker images
(`tools/Dockerfile`), the sqlite tool image and GitHub Actions. CI does not run ZAP and Nuclei: before
merging an update of these two, run `scripts/rc-checks.sh` on the pull request's branch. Minor and patch updates are grouped into one pull request per ecosystem; major
updates come separately; Python stays on 3.14.x and HAProxy on the 3.4 LTS branch. All images
also install the distribution's security fixes at build time (`apt-get upgrade` in the Python
images, `apk upgrade` in the proxy image), so Debian and Alpine fixes arrive with the next build
even before the official base images are rebuilt; Trivy findings with a fix therefore rarely need
a `.trivyignore` entry. CI runs on each pull request; merge it on GitHub
when it is green, then `git pull`.

## CI

[`ci.yml`](../.github/workflows/ci.yml) runs on every push to `main`, on every pull request, every
Monday and as part of each release:

| Job | What it does |
| --- | --- |
| `collector`, `frontend` | ruff lint (including bandit rules) and format check, type hints (mypy), tests with coverage on Python 3.14; the coverage table is shown in the run summary |
| `SonarQube Cloud` | Code analysis (bugs, code smells, security hotspots, duplication, coverage); fails when the quality gate "Sonar way" fails (new issues, coverage of new code below 80 %, duplication); skipped where the `SONAR_TOKEN` secret is not available (Dependabot pull requests) |
| `Secrets in git history (gitleaks)` | Scans every commit with [gitleaks](https://github.com/gitleaks/gitleaks) for keys, tokens and passwords (findings are redacted in the log) |
| `Docker images build and scan` | Lints the Dockerfiles ([Hadolint](https://github.com/hadolint/hadolint), with ShellCheck for `RUN`), builds the three images, runs the proxy smoke test, scans the images with [Trivy](https://trivy.dev/) and checks the Dockerfiles for misconfigurations; outside pull requests the Trivy findings also go to the repository's **Security → Code scanning** tab (SARIF), where they stay open until a later scan no longer finds them |

- **Vulnerabilities:** Trivy fails on CRITICAL and HIGH vulnerabilities that already have a fix
  (`--ignore-unfixed`). Accepted exceptions go to [`.trivyignore`](../.trivyignore) with a reason
  and an expiry date. The Monday run catches vulnerabilities published after the last change; a
  failed scheduled run is reported by e-mail.
- **Response policy:** CRITICAL with a fix → patch release soon; HIGH with a fix → next planned
  release; the rest → regular Dependabot updates.
- **Dockerfile and secret checks:** Hadolint and gitleaks fail on any finding. The checker images are pinned
  by tag and digest in `tools/Dockerfile` and updated by Dependabot.
- **False positives:** ruff findings are silenced only with `# noqa: S…` plus a comment why;
  SonarQube findings in Python with `# NOSONAR` plus a comment, elsewhere by "Accept" in SonarQube
  with a reason. The small JavaScript files are analysed but left out of the coverage figures: the
  project has no JavaScript tests (they would need Node.js and a test framework only for a few
  buttons), so their coverage would always be 0 %.

Releases are described in [releasing](releasing.md).
