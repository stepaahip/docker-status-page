# Dashboard

All pages are server-rendered and reload themselves every 30 seconds (except Settings).
JavaScript is used only for small extras: the Refresh button, loading logs and inspect data,
saving settings, the Copy buttons and the **↑ Top** button on long pages. The dashboard
only reads: it never starts, stops or removes anything. Where cleaning up makes sense, it shows a
`docker` command to copy and run on the host yourself.

![Dashboard](images/dashboard.png)

## Pages

| Page | Content |
| --- | --- |
| `/` | "Needs attention" block and container table: status + health, image, CPU, memory, disk (writable layer), published ports (links), networks, start time |
| `/?q=…&state=…&sort=…&order=…` | Search, quick filters and sorting (see below) |
| `/?label=key`, `/?label=key=value`, `/?network=name` | Container table filtered by label or network |
| `/containers/<id>` | Details: overview, resources (CPU, memory, disk, network and block I/O, processes), state, metrics history, last healthcheck results, recent events, published ports, networks with IPv4/IPv6/MAC and gateway, mounts, all labels |
| `/containers/<id>/logs?lines=…` | Container logs on demand |
| `/containers/<id>/inspect` | Full `docker inspect` JSON on demand |
| `/compose`, `/compose/<project>` | Docker Compose projects and project details |
| `/networks`, `/networks/<name>` | Networks and network details |
| `/networks/<name>/inspect` | Full `docker network inspect` JSON on demand |
| `/events?container=…&action=…&period=…` | Docker events: what happened to containers (see below) |
| `/labels?q=…` | All label keys and values, each linking to the filtered container table |
| `/images`, `/images/<id>` | Images and image details |
| `/volumes`, `/volumes/<name>` | Volumes and volume details |
| `/metrics` | Prometheus metrics, see [metrics](metrics.md); also the **Metrics ↗** button in the header |
| `/settings` | Settings that can be changed without a restart (theme, refresh, collection interval, …), see [configuration](configuration.md#settings-page) |
| `/about` | What the dashboard is, version, commit and build date, documentation links, license |

Search, filters and sorting are plain links and GET forms: the URL can be bookmarked and survives
the auto-refresh. Removed objects answer 404.

Every page has the version in the top-right corner (hover for commit and build date), above the
**Settings**, **Metrics ↗** and **Refresh** buttons, and a footer with links to the About page and the GitHub
repository, the version with its commit and the license. The colour theme is light by default;
`dark` switches to dark, `system` follows the browser / OS setting (Settings page or
`DASHBOARD_THEME`).

## Containers

- `q`: case-insensitive search in name, image, ID, status, health, Compose project/service,
  networks, label keys and values (`key=value` works too), ports and mounts. Several words must
  all match.
- `state`: quick filters `all`, `running`, `stopped`, `problems` (with counts).
- `sort`: click a column header (`name`, `status`, `cpu`, `memory`, `disk`, `started`); click again
  to reverse. Metrics sort biggest first; unknown values (e.g. CPU of a stopped container) always
  go last and are shown as `—`, never as `0`.

**"Needs attention"** lists containers that are unhealthy, restarting, dead, killed by OOM, stopped
with an exit code other than `0` or `143` (`143` = SIGTERM, a normal `docker stop`), or restarted
3+ times by their restart policy. Such rows are also marked in the table. For an unhealthy
container it adds how many checks failed in a row and the first line of the last healthcheck
output, which usually says why (`connection refused`, an HTTP status, …); the container page lists
the last 5 results with their full output (up to 1 KB each). Exit codes are explained
on the detail page (e.g. `137` = SIGKILL: `docker kill`, stop timeout or out of memory).

## Metrics history

The **History** block on the container page has four charts: CPU, memory, network (received / sent)
and block I/O (read / write), for the last 5, 15 or 60 minutes (`?period=`). If
`COLLECTOR_HISTORY_MINUTES` (Settings page) is more than 60, the whole kept time is offered too.

- One point per collector pass, so 5 minutes are about 10 points at the default interval. Hover
  over a chart for the values and the time (UTC). Network and block I/O are rates between two passes.
- **0** means the container was stopped; a restart is a drop to 0. **A gap** means unknown: the
  collector was not running, or Docker returned no stats (also while a container is paused).
- The scale goes from 0 to the largest value of the period; the memory limit is written next to
  the title. With more than 240 points neighbours are averaged; "max" is still the real peak.
- The history belongs to the container: a recreated one (`docker compose up` after a change) starts
  with an empty history. For long-term history use [Prometheus](metrics.md).

## Events

The **Events** tab is a timeline of what happened to containers, newest first: created, started,
health changes, killed (with the signal), exited (with the exit code and its meaning), out of
memory, restarted, removed. `docker stop` shows as "killed SIGTERM", then "exited 143"; a crash as a
red "exited" with its code.

- Filters: container (also earlier containers with the same name, e.g. recreated by Compose),
  event type and period (last hour, 24 hours, 7 days, all). At most the newest 500 are listed.
- Containers that still exist link to their page; removed ones are marked.
- The container page shows its last 10 events, with a link to all events of that name.
- Events are collected by the collector all the time (not only during passes) and kept for
  `COLLECTOR_EVENTS_RETENTION_DAYS` (7, Settings page), at most 10 000. Events from a time when
  the collector was down for longer may be missing.

## Logs and inspect

The container page has **Logs** links (100 / 500 / 1000 lines / All) and a **Container inspect**
link; both open a separate tab and load nothing until clicked.

- The dashboard has no Docker access, so it asks the collector through a request file (see
  [architecture](architecture.md#requests-from-the-dashboard)). Typical latency: under 1 s.
- Logs are stdout + stderr with timestamps; **All** is capped at `COLLECTOR_LOGS_MAX_MB` (50 MB)
  and then keeps only the newest part ("truncated"). **Download .txt** saves what was loaded, which
  is also useful before a container is removed (Docker deletes its logs with it).
- Inspect shows the full `docker inspect` JSON with **Reload** and **Download .json**. Networks
  have the same inspect page.
- **Hidden environment values:** the collector replaces environment variable values with `***`
  when the name contains `PASSWORD`, `PASSWD`, `PASS`, `SECRET`, `TOKEN`, `KEY`, `CREDENTIAL`,
  `AUTH` or `PRIVATE` (any case), and the user and password in URLs
  (`postgres://app:pw@db` → `postgres://***@db`). The page says how many values are hidden. It is a
  safety net, not a guarantee: a secret in a variable with an innocent name is still shown. With
  `COLLECTOR_INSPECT_SHOW_SECRETS=true` the page also offers **Show values** / **Hide values**,
  which load the data again unmasked; without it the collector refuses such requests.
- Nothing is stored: logs and inspect data are read fresh on every load, served once and deleted.
  Logs are shown as Docker returns them, without any masking: they can contain secrets, see
  [SECURITY.md](../SECURITY.md).
- Containers with a logging driver that Docker cannot read back (e.g. `none`) show Docker's error.

## Manual refresh

The **Refresh** button asks the collector for a pass right away. It stays disabled
("Collecting…") until the pass is done, then the page reloads. Repeated clicks do not queue extra
passes. If the collector does not answer within 60 s, the button becomes active again with a hint.

## Compose projects

Docker has no "stack" object: Compose puts labels on the containers and volumes it creates
(`com.docker.compose.project`, `.service`, `.project.working_dir`, `.project.config_files`), and
the dashboard groups by them. The compose files themselves are not read, so services that were
never created are not shown, and after `docker compose down` a project disappears (if named volumes
remain, it is listed as *down*). Project state: running / partial / stopped / down.

The project page lists services with replicas and status, containers, networks, volumes, the
project directory and compose files, and offers copyable `docker compose -p … ps -a` and `logs`
commands, plus `up -d` and `down` when the compose file path is known.

## Images

- Filters All / In use / Unused / Dangling; search by tag, digest, ID, label and container name.
- "In use" = used by any container, running or stopped (Docker would not prune it either).
- Image sizes include layers shared with other images, so their sum can be larger than the real
  disk usage, which is shown separately (from `docker system df`).
- *Dangling* images have no tag (`<untagged>`): a newer build or pull took the name over. To
  recognise them, the page shows the repository from the image digest, or "likely an older build
  of X" when a tagged image has the same command, workdir and platform.
- Each unused image has a **Copy** button for its `docker rmi …` command (with all its tags); the
  Unused and Dangling filters offer `docker image prune -a` / `docker image prune` (whole host).

## Volumes

- Filters All / In use / Unused / Anonymous; sorting by size.
- "Unused" = not mounted by any container, running or stopped. *Anonymous* volumes get a random
  64-character name from Docker (a `VOLUME` line in a Dockerfile, `docker run -v /path`); they are
  easy to forget and pile up.
- Sizes are measured every 5 minutes (`docker system df`); "—" = not measured yet or not supported
  by the volume driver. Driver options that look like credentials are masked as `***`.
- Copyable `docker volume rm …`; the Unused filter offers `docker volume prune -a` (Docker 23+),
  the Anonymous filter `docker volume prune`. Removing a volume deletes its data, and the page says so.

## Networks

- Every network is listed, also those no container uses. Filters All / With containers / Unused;
  search by name, subnet, IP, container or label.
- The detail page shows ID, settings (IPv4/IPv6, internal, attachable), subnets with gateway, the
  usable address range and, on Docker 29+, how many addresses are in use and free, plus the
  connected containers with IPv4, IPv6 and MAC address.
- IP addresses exist only while a container runs: stopped containers are listed without them.
- Built-in `bridge`, `host` and `none` are marked and never get a remove command; other unused
  networks get `docker network rm …`, the Unused filter `docker network prune`.
