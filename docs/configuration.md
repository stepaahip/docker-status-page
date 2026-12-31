# Installation and configuration

## Requirements and platforms

- Docker Engine with the Docker Compose plugin.
- Images are published for **linux/amd64** and **linux/arm64**; Docker picks the right one.

| Platform | Status |
| --- | --- |
| Linux, amd64 | Tested |
| Linux, arm64 (Raspberry Pi with a 64-bit OS, ARM servers) | Supported (arm64 images); 32-bit ARM is not supported |
| macOS, Windows (Docker Desktop) | Expected to work with `DOCKER_GID=0`, not tested |

Docker Desktop runs containers in a Linux VM and passes `/var/run/docker.sock` through to them,
so the Compose file stays the same. What differs is `DOCKER_GID`: it is the group of the socket
**inside that VM**, usually `0` (and `stat -c` does not exist on macOS anyway). Paths shown by the
dashboard (e.g. volume locations) are paths inside the VM.

## Install

Every [GitHub Release](https://github.com/stepaahip/docker-status-page/releases) has the two files
needed to run it attached: `docker-compose.yml` (pointing to that release's images) and
`env.example` (all settings). The source code is not needed.

```bash
mkdir docker-status-page && cd docker-status-page
curl -fsSLO https://github.com/stepaahip/docker-status-page/releases/latest/download/docker-compose.yml
curl -fsSL -o .env.example https://github.com/stepaahip/docker-status-page/releases/latest/download/env.example   # optional
echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)" > .env   # Linux; see .env.example
docker compose up -d
docker compose ps        # all three services should become "healthy"
```

Open http://127.0.0.1:8000. `latest` is the newest final release; for a specific one replace
`latest/download` with `download/vX.Y.Z`.

A `git clone` of the repository works the same way (it contains the same `docker-compose.yml`);
it is only needed for development.

## Services

| Service (container name) | Image | Access |
| --- | --- | --- |
| `docker-proxy` (`docker-status-proxy`) | `ghcr.io/stepaahip/docker-status-page/docker-proxy` | Docker socket; internal `docker-api` network, no published port |
| `collector` (`docker-status-collector`) | `ghcr.io/stepaahip/docker-status-page/collector` | Docker API through the proxy, `data` volume (read-write), `trigger` volume; internal `docker-api` network only |
| `frontend` (`docker-status-frontend`) | `ghcr.io/stepaahip/docker-status-page/frontend` | `data` volume **read-only**, `trigger` volume, port `127.0.0.1:8000` |
| `sqlite` (optional, profile `tools`) | `alpine/sqlite` (version and digest in `docker-compose.yml`) | `data` volume read-only, no network |

The `sqlite` service is only a CLI for manual inspection and is not started by
`docker compose up`. SQLite itself is a library inside the Python processes: no server, no port.

The `tools` profile only keeps `sqlite` out of `docker compose up`. To use it, run it on demand:
`docker compose run --rm sqlite` (naming a service in `docker compose run` enables its profile
automatically; `docker compose --profile tools run --rm sqlite` is the same, spelled out). It
opens the database read-only (`-readonly`) and exits with `.quit` or Ctrl+D.

## Common commands

```bash
docker compose logs -f collector                 # collection passes
docker compose run --rm sqlite                   # interactive SQLite shell (read-only)
docker compose run --rm sqlite -readonly /data/docker_status.db "SELECT name, status FROM containers;"
docker compose pull && docker compose up -d      # after changing the version in docker-compose.yml
docker compose down                              # stop (the data volume is kept)
```

**Upgrade:** get the new `docker-compose.yml` (download it from the release again, or `git pull`
in a clone; a release changes the image version in it), then
`docker compose pull && docker compose up -d`. Your `.env` is kept. Database changes are applied automatically by the
collector on start; existing data is kept.

## Settings

All settings are environment variables, set in `.env` (see [`.env.example`](../.env.example), where
every option is listed with its default). Only `DOCKER_GID` is required. Settings marked **UI** in
the tables below can also be changed on the [Settings page](#settings-page) without a restart.

### Compose

| Variable | Default | Meaning |
| --- | --- | --- |
| `DOCKER_GID` | — (required) | Group ID of `/var/run/docker.sock` on the host: `stat -c %g /var/run/docker.sock` |
| `DASHBOARD_BIND` | `127.0.0.1` | Address the dashboard is published on. There is no authentication: do not use `0.0.0.0` without a reverse proxy with auth |
| `DASHBOARD_PORT` | `8000` | Port on the host |
| `DASHBOARD_ALLOWED_HOSTS` | `127.0.0.1,localhost,[::1]` | Host names the dashboard answers to (see below) |
| `COMPOSE_FILE` | — | Development: `docker-compose.yml:docker-compose.dev.yml` builds the images locally (see [development](development.md)) |

### Collector

| Variable | Default | Meaning |
| --- | --- | --- |
| `COLLECTOR_INTERVAL_SECONDS` | `30` | **UI.** Pause between collection passes |
| `COLLECTOR_MAX_WORKERS` | `8` | Containers inspected in parallel |
| `COLLECTOR_LOG_LEVEL` | `INFO` | **UI.** `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `COLLECTOR_COLLECT_SIZE` | `true` | **UI.** Container disk usage, volume sizes and real image disk usage; set to `false` if collection becomes slow on hosts with many large containers |
| `COLLECTOR_LOGS_MAX_MB` | `50` | **UI.** Size cap for container logs opened from the dashboard |
| `COLLECTOR_MEMORY_LIMIT` | `512m` | Memory limit of the collector container; opening logs takes 5–7 times `COLLECTOR_LOGS_MAX_MB`, so above 70 raise this too |
| `COLLECTOR_INSPECT_SHOW_SECRETS` | `false` | `true` adds a **Show values** button to the inspect page that loads secret-looking environment values unmasked (see [dashboard](dashboard.md#logs-and-inspect)) |
| `COLLECTOR_EVENTS_RETENTION_DAYS` | `7` | **UI.** How long Docker events are kept (at most 10 000 in any case) |
| `COLLECTOR_HISTORY_MINUTES` | `60` | **UI.** How long the metrics history for the charts on the container page is kept: up to `1440` (24 hours), `0` turns it off and deletes it. One hour takes about 1 MB for 50 containers, 24 hours up to about 50 MB |
| `COLLECTOR_DISK_USAGE_INTERVAL_SECONDS` | `300` | **UI.** How often volume sizes and real image disk usage are measured (`docker system df`) |
| `COLLECTOR_DB_PATH` | `/data/docker_status.db` | SQLite file (outside Docker: `db/data/docker_status.db`) |
| `COLLECTOR_TRIGGER_DIR` | `/trigger` | Directory shared with the dashboard for refresh, logs and inspect requests (outside Docker: `db/trigger`) |

### Dashboard

| Variable | Default | Meaning |
| --- | --- | --- |
| `DASHBOARD_REFRESH_SECONDS` | `30` | **UI.** Browser auto-refresh period |
| `DASHBOARD_STALE_AFTER_SECONDS` | `90` | **UI.** Show a "data is stale" warning after this age |
| `DASHBOARD_THEME` | `light` | **UI.** Colour theme: `light`, `dark` or `system` (follows the browser / OS setting) |
| `DASHBOARD_DB_PATH` | `/data/docker_status.db` | SQLite file written by the collector |
| `DASHBOARD_TRIGGER_DIR` | `/trigger` | Shared directory for requests to the collector |

Invalid values in `.env` (numbers, log level, theme) stop the service at start-up with a clear
error. An empty value (`VAR=`) means the built-in default.

### Settings page

`/settings` (the **Settings** button in the header) changes the settings marked **UI** above
without a restart. `.env` stays the base: a value saved on the page overrides the variable with the
same name, survives restarts and upgrades, and **Reset to .env** (or **Reset to default** when the
variable is not set) removes the override again. The page shows for every setting the value in
use, where it comes from (`.env`, Settings page or default) and the value in `.env`.

- The collector checks every value with the same rules as the environment variable; a wrong value
  is rejected with the reason and nothing is saved. It logs every change (`KEY: old -> new`).
- If saved values no longer fit (for example after an upgrade changed a rule), the service starts
  with the `.env` values, logs an ERROR and the page shows the reason and the ignored values, so
  they can be reset.
- Infrastructure and security settings (`COLLECTOR_MAX_WORKERS`, `COLLECTOR_INSPECT_SHOW_SECRETS`,
  `DASHBOARD_ALLOWED_HOSTS`, addresses, ports, paths) stay in `.env`: the page only shows them.
- There is no authentication: anyone who can open the dashboard can change these settings. None of
  them gives access to more data.

### Allowed host names

The dashboard answers only requests whose `Host` header (the name in the browser's address bar,
without the port) is in `DASHBOARD_ALLOWED_HOSTS`; any other name gets `400 Invalid host header`.
This blocks **DNS rebinding**: a malicious website that points its own domain at `127.0.0.1` could
otherwise read the dashboard from your browser as if it were the same site.

Add a name when you open the dashboard by another one, e.g. behind a reverse proxy
(`DASHBOARD_ALLOWED_HOSTS=127.0.0.1,localhost,status.example.com`) or by the host's LAN address
with `DASHBOARD_BIND` (which needs authentication in front first, see
[SECURITY.md](../SECURITY.md)). `*.example.com` matches subdomains; `*` turns the check off and is
not recommended. Prometheus scraping `127.0.0.1:8000` works with the default.

## What the Compose file sets up

- **Hardening** of all three containers: non-root user (UID 10001 in the collector and the
  frontend, `haproxy` in the proxy), read-only root filesystem, all Linux capabilities dropped,
  `no-new-privileges`, memory and process limits, health checks, `restart: unless-stopped`. Base images pinned by digest
  (Python 3.14 on Debian slim, HAProxy 3.4 LTS on Alpine), Python packages installed from lock
  files with hashes, no `pip` in the final images.
- **Docker API proxy:** only `docker-proxy` mounts the Docker socket and passes only read requests
  (see [architecture](architecture.md#docker-api-proxy)). Its log (`docker compose logs docker-proxy`)
  contains only denied requests and errors.
- **Collector network:** the internal network `docker-status-page_docker-api` (`internal: true`),
  shared only with the proxy: the collector reaches Docker as `tcp://docker-proxy:2375` and has no
  internet access. The frontend stays on the default network with its published port.
- **Docker socket group:** the proxy runs as a non-root user and gets socket access through
  `group_add: DOCKER_GID`, because the socket's group ID differs between hosts.
- **Health checks:** the proxy is healthy while Docker answers `/_ping` through it, and the
  collector starts only after that; the frontend answers `GET /healthz`; the collector is healthy while it has
  completed a successful pass within the last 3 intervals (heartbeat file in `/tmp`). If Docker
  becomes unreachable, the collector turns `unhealthy`.
- **Graceful stop:** `stop_grace_period: 30s` lets the collector finish the current pass on
  `docker stop`.
- **Log rotation:** each service keeps at most 3 log files of 10 MB (`json-file` driver). Without
  limits Docker keeps container logs forever in `/var/lib/docker/containers/`. To limit the logs of
  **all** containers on the host, set the same options in `/etc/docker/daemon.json`
  (`{"log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "3"}}`), restart
  Docker and recreate the containers (the setting applies when a container is created).
- **Data:** the SQLite file lives in the named volume `docker-status-page_data` and survives
  `docker compose down` and upgrades. `docker compose down -v` deletes it; the next pass rebuilds it.

## Version

The version is shown in the top-right corner of the dashboard, in `/metrics`
(`docker_status_build_info`), in the collector's first log line and in the images' OCI labels
(`docker inspect`). Released images carry the release version (`1.0.0`); images built locally show
`dev` unless `APP_VERSION` is set (see `.env.example`).
