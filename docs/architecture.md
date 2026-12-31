# Architecture

```mermaid
flowchart LR
    Engine[Docker Engine] -->|Docker socket| Proxy[Docker API proxy<br/>HAProxy, read-only]
    Proxy -->|Allowed GET requests| Collector[Python Collector]
    Collector -->|Read / write snapshots| DB[(SQLite file)]
    DB -->|Read-only queries| Web[FastAPI + Jinja2]
    Web -->|Request files: refresh, logs, inspect| Collector
    User[Browser] -->|HTTP| Web
```

Three containers, managed by Docker Compose:

| Service | Role | Access |
| --- | --- | --- |
| **docker-proxy** | HAProxy in front of the Docker socket: passes only the read requests the collector needs, everything else gets `403` | Docker socket; only the internal `docker-api` network, no published port |
| **collector** | The only writer and the only service that reads Docker (through the proxy). Reads containers, images, volumes and networks every 30 s and stores the latest state in SQLite | Docker API through the proxy (`DOCKER_HOST`), database read-write; only the internal `docker-api` network (no internet) |
| **frontend** | Read-only dashboard (FastAPI + Jinja2) and Prometheus `/metrics` | Database read-only (SQLite `mode=ro`), no Docker access |

SQLite is a file in a shared volume, not a server: no container, no port, no network exposure.
The trust boundaries are described in [SECURITY.md](../SECURITY.md).

## Docker API proxy

The Docker socket gives full control over the host, and Docker cannot limit it to reading. So the
socket is mounted only into a small HAProxy container ([`docker-proxy/haproxy.cfg`](../docker-proxy/haproxy.cfg)),
and the collector reaches the API over TCP on an internal network (`DOCKER_HOST=tcp://docker-proxy:2375`).
The proxy passes a request only if both are true:

- the method is `GET` or `HEAD`;
- the path is one the collector uses: `/_ping`, `/version`, the container list, container
  inspect, stats and logs, image list and inspect, volume list, network list and inspect,
  `/system/df` and `/events`, with an optional API version prefix (`/v1.47/...`).

`/events` is a stream of what happens to containers, networks, images and volumes; it carries
names, image names and container labels, nothing the container list does not already show.

Containers and images are addressed by ID only, and the path is matched exactly as sent, so
names, `..` and encoded slashes never match. Everything else gets `403`: creating, starting,
stopping, deleting, `exec`, builds, but also reads that would expose more than the dashboard
needs (container files via `archive` / `export`, `docker save`, `attach`, `/info`, secrets). Even a compromised collector therefore cannot change anything in Docker.

The proxy logs only denied requests and errors: every line in `docker compose logs docker-proxy`
is worth a look. A new feature that needs another endpoint must add its path to the allow list and
to the smoke test (`docker-proxy/tests/smoke.sh`), which CI runs against a fake Docker socket.

## Collection pass

- One pass every `COLLECTOR_INTERVAL_SECONDS` (30 s). A one-shot stats call takes 1–2 s per running
  container, so containers are inspected in a thread pool (`COLLECTOR_MAX_WORKERS`, 8): on a test
  host with 7 running containers a pass took 13.7 s with 1 worker and 1.9 s with 8.
- Images and volumes come from one list call each (plus one `docker image inspect` per image not
  seen before; an image ID never changes its content). Networks need one `docker network inspect`
  each, the only call that lists the containers' IP addresses.
- Volume sizes and real image disk usage come from `docker system df`, which walks through volume
  contents (1.4 s on a host with 103 volumes), so it runs every 5 minutes, not on every pass.
- All database writes of a pass are one transaction, done in the main thread.
- **Docker events** are read in their own thread, independent of passes (see below).
- **Docker unavailable:** the pass is logged as failed, the database is not changed, and the
  collector reconnects on the next pass instead of crashing.
- **Graceful shutdown:** `SIGTERM` (`docker stop`) or `SIGINT` lets the current pass finish and
  commit, then the collector exits.

## Docker events

A background thread in the collector (`app/events.py`) keeps a streaming `GET /events` request
open, filtered to container events (`create`, `start`, `health_status`, `kill`, `die`, `oom`,
`restart`, `destroy`), and stores each one in the `events` table with its own SQLite connection.

- Only a few fields are stored: time, container ID and name, image, Compose project, the action and
  its detail (exit code, signal, new health state). No labels, no environment.
- **Resuming:** the proxy closes a quiet stream after 5 minutes, and Docker or the network may
  break it. The thread then reconnects with `since` = the time of the last stored event, so nothing
  in between is lost; that event comes again and is ignored by the table's unique key. Docker keeps
  only a short buffer of past events, so events from a longer collector downtime are missing. If
  Docker is unavailable, the thread retries with a growing pause (up to 30 s).
- **Cleanup:** every hour events older than `COLLECTOR_EVENTS_RETENTION_DAYS` (7) are deleted, and
  never more than 10 000 are kept.
- The dashboard reads them for the Events page, "Recent events" on the container page and
  `docker_status_container_events_last_hour` in `/metrics`.

## Requests from the dashboard

The dashboard cannot reach Docker. When it needs the collector, it writes a small file into the
shared trigger directory; the collector validates it and answers. This keeps the services
decoupled and the dashboard without Docker access and without write access to the database.

**Manual refresh:**

```mermaid
sequenceDiagram
    participant B as Browser
    participant F as Frontend
    participant T as trigger/refresh.request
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

Repeated clicks do not queue extra passes. A refresh request older than 120 s is treated as
abandoned (collector down), so the button never stays disabled forever.

**Logs and inspect:** the dashboard writes `logs/<random id>.request` with the container (or
network) ID and what to read: logs with a line count, `"kind": "inspect"` (optionally
`"reveal": true`) or `"kind": "network_inspect"`. The collector reads exactly that from Docker, writes the result
(`<id>.log`, then `<id>.json` as "done") and deletes the request; the dashboard serves the result
once and deletes it. Unclaimed results are removed after 5 minutes.

- The collector validates every request: ID format (hex IDs only, no names or paths), allowed line
  counts and request kinds. A request can only make it read data about one container or network.
- Secret-looking environment values in container inspect data are hidden by the collector
  (`app/masking.py`) before the result is written, so they never reach the shared directory. A
  `"reveal": true` request is served only when `COLLECTOR_INSPECT_SHOW_SECRETS=true`.
- At most 5 requests may wait at a time; requests older than 120 s are dropped.

**Settings:** the dashboard writes `settings/<random id>.request` with the changed keys
(`{"changes": {"KEY": "value" | null}}`, `null` = back to `.env`). The collector checks the keys
against an allow list and every value with the same loader as the environment
(`load({**env, **overrides})`), then either rejects the request with a message or saves the
overrides in the `ui_settings` table and applies them at once; it answers with
`settings/<id>.json`. Collector settings take effect from the next poll (the interval, log level,
disk usage and log size cap); dashboard settings (`DASHBOARD_*`) are stored the same way and read
by the dashboard on every page. The collector publishes the effective values, `.env` values and
sources as JSON in the `app_status` table for the Settings page. The healthcheck reads the current
interval from the heartbeat file, so a longer interval set on the page does not make the container
unhealthy.

- `POST` requests need the `X-Requested-By: dashboard` header, so other websites cannot trigger
  them from a user's browser, and every request must be addressed to an allowed host name
  (`DASHBOARD_ALLOWED_HOSTS`), which stops DNS rebinding.

## Storage

Default file: `/data/docker_status.db` in the `data` volume (`db/data/docker_status.db` when
running outside Docker). The schema is created by the collector on start.

- **Metrics history:** `metrics_history` holds one row per container and pass (CPU, memory, network
  and block I/O totals, PIDs, whether it was running, its start time) for the charts on the
  container page. It takes no extra Docker requests. Every pass deletes rows older than
  `COLLECTOR_HISTORY_MINUTES`, rows of removed containers and everything above 200 000 rows. The
  totals are stored as Docker reports them; the dashboard computes the rates (`app/history.py`) and
  draws the charts as SVG (`app/charts.py`). The start time shows a restart, after which the totals
  begin at 0 again.
- **Events:** one row per Docker container event, kept for
  `COLLECTOR_EVENTS_RETENTION_DAYS` and at most 10 000 rows (see [Docker events](#docker-events)).
- **Settings:** `ui_settings (key, value, updated_at)` holds only the values saved on the
  Settings page; `app_status (key, value, updated_at)` holds status JSON the collector publishes
  for the dashboard (effective settings and their sources).
- **Latest state only:** one row per container ID, image ID, volume name and network ID, written with
  `INSERT ... ON CONFLICT DO UPDATE`. Only the two tables above keep more.
- All rows seen in a pass get the same `last_seen_at`; after a successful listing, rows with an
  older value (objects removed from Docker) are deleted. If the listing fails, nothing is deleted;
  if one container's snapshot fails, its previous row is kept.
- Labels, networks, mounts and ports are stored as JSON text; unavailable metrics as `NULL`,
  never `0`.
- **Schema upgrades:** columns added in later versions are created with `ALTER TABLE ... ADD COLUMN`
  on start, so existing databases keep their data.
- All SQL uses parameters; statements are constants, never built with string formatting.

## Collected data

**Containers**

| Field | Description |
| --- | --- |
| `id`, `name`, `image`, `image_id` | Identity; the image ID links the container to its image even after a re-tag |
| `status`, `health` | Running, exited, paused, …; healthcheck state (empty without a healthcheck) |
| `health_log`, `health_failing_streak` | Last 5 healthcheck results, newest first (time, exit code, output capped at 1 KB); failed checks in a row. The only command output that is stored (see [SECURITY.md](../SECURITY.md#known-limitations)) |
| `created_at`, `started_at`, `finished_at` | Lifecycle timestamps |
| `exit_code`, `restart_count`, `oom_killed` | Last exit code; restarts by the restart policy; last stop caused by the OOM killer |
| `labels`, `is_compose`, `compose_project`, `compose_service` | All labels and Compose metadata from them |
| `networks` | Attached networks, or the network mode (`host`, `none`, `container:<id>`) |
| `ports` | Published ports: host IP, host port, container port, protocol |
| `mounts` | Bind mounts (host path), volumes (name), tmpfs; destination and read-only flag |
| `cpu_percent`, `mem_usage_bytes`, `mem_limit_bytes`, `mem_percent` | Point-in-time resource usage |
| `net_rx_bytes`, `net_tx_bytes`, `block_read_bytes`, `block_write_bytes` | Network (all interfaces) and block I/O totals since the container started |
| `pids`, `pids_limit` | Processes and threads; the limit only if one is set (`pids_limit` in Compose) |
| `size_rw_bytes`, `size_root_fs_bytes` | Writable layer; whole filesystem including (shared) image layers |
| `last_seen_at` | Last successful observation |

Accuracy notes:

- CPU and memory are point-in-time values, not averages. CPU % can be unavailable when Docker
  returns no usable counters: shown as `—`, never `0`.
- Memory is Docker's raw `memory_stats.usage`; `docker stats` subtracts cache, so it can show less.
- Stopped containers have no live stats.
- Network and block I/O are totals since the container started, the same values as `docker stats`
  (NET I/O, BLOCK I/O), not rates; they restart from zero with the container. A container without
  its own network stack (`network_mode: host` or `none`) has no network values, and some storage
  setups report no block I/O: both are shown as `—`, never `0`. In Prometheus, `rate()` turns them
  into bytes per second.
- Disk usage comes from one `GET /containers/json?size=true` call per pass. Docker scans the
  container layers for it, which can be slow on hosts with many large containers
  (`COLLECTOR_COLLECT_SIZE=false` turns it off). Volume contents are not included.

**Images** (one row per image ID): tags (none = *dangling*), digests, creation time, size, labels,
architecture, OS, default command and working directory.

**Volumes** (one row per name): driver, scope, creation time, labels, driver options (values that look
like credentials masked as `***`), anonymous flag, Compose project, size. The host path
(`Mountpoint`) is not stored.

**Networks** (one row per network ID): name, driver, scope, creation time, IPv4/IPv6/internal/attachable
flags, subnets with gateway and dynamic address pool (and on Docker 29+ the number of addresses in use
and free), driver options (masked like volumes), labels, Compose project, and the endpoints of running
containers (IPv4, IPv6, MAC).

Which containers use an image, a volume or a network is not stored separately: the dashboard derives
it from the container rows, so the data cannot get out of sync.

## Design decisions

**SQLite instead of PostgreSQL:** one host with modest metadata. SQLite needs no database server.
PostgreSQL can be reconsidered for concurrent writers, several hosts or long histories.

**Python collector with the Docker SDK:** Python is a common language for infrastructure
automation, and the Docker SDK is the supported high-level client for the Docker Engine API (the
`docker` CLI is never called).

**FastAPI + Jinja2 instead of a JavaScript framework:** server-rendered tables are enough, keep the
project Python-based and need no build step; plain JavaScript only for a few buttons.

**Latest state instead of a time series:** an upsert-based table is simple to build and operate.
Prometheus can keep the history from `/metrics`; a short built-in history is on the
[roadmap](roadmap.md).

**Files between the services instead of an API:** the dashboard gets no Docker access and no write
access to the database; the collector needs no open port.

**HAProxy as the Docker API proxy:** a well-known, small proxy (official Alpine image) with a
short, readable allow list, instead of a dedicated socket-proxy project or a proxy written in
Python. The configuration is baked into an own image, checked with `haproxy -c` at build time and
scanned, signed and released like the other two images.
