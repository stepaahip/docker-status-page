# Security policy

Docker Status Page is a read-only dashboard for **one trusted host**. It is meant to run on
`127.0.0.1` for the host's owner, not to be exposed to a network as it is.

## Supported versions

Only the latest release (and `main` before the first release) gets security fixes.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting:
**Security → Report a vulnerability** in this repository.

## Security model

- **Only the collector can reach Docker.** It talks to the Docker socket, which gives host-level
  control: a read-only (`:ro`) mount does not make the Docker API read-only. The collector runs
  as a non-root user with no network (`network_mode: none`), all capabilities dropped,
  `no-new-privileges` and a read-only root filesystem.
- **The dashboard (frontend) has no Docker access** and opens the database read-only. It asks the
  collector for extra work (a refresh, logs, inspect data) only through request files that the
  collector validates: the only possible actions are reading data about one container or network.
- **No endpoint changes anything in Docker.** The dashboard only shows `docker` commands
  for the user to copy and run themselves.
- **Localhost only by default:** the dashboard is published on `127.0.0.1`. Its only `POST`
  requests (refresh, logs, inspect) require an `X-Requested-By` header, so other websites cannot
  trigger them from a user's browser.
- **DNS rebinding is blocked:** a malicious website can point its own domain at `127.0.0.1` and
  then talk to the dashboard from the user's browser as the same site, with any headers. The
  dashboard therefore answers only requests addressed to an allowed host name
  (`DASHBOARD_ALLOWED_HOSTS`, by default `127.0.0.1`, `localhost`, `[::1]`); anything else gets
  `400`. FastAPI's API docs (`/docs`, `/openapi.json`) are disabled,
  and every value is HTML-escaped by Jinja2.
- **SQLite is a file**, never exposed over the network; the dashboard opens it with `mode=ro`.
- **Supply chain:** dependencies are installed from lock files with hashes, base images and
  GitHub Actions are pinned by digest / commit SHA, Dependabot proposes updates weekly, and CI
  scans the images (Trivy) and the code (ruff bandit rules, SonarQube Cloud). Released images
  are signed with cosign (keyless) and carry an SBOM; see
  [docs/releasing.md](docs/releasing.md#signatures-and-sbom) for how to verify them.

## Known limitations

These are accepted for a localhost-only tool and must be solved before exposing the dashboard:

- **No authentication.** Anyone who can open the dashboard sees everything on it. Put it behind a
  reverse proxy with authentication and TLS before making it reachable from other machines.
- **Sensitive data is shown:** container labels, container logs, bind-mount host paths and
  Compose project paths are shown in full. On the inspect page the collector hides environment
  values whose names look secret (`PASSWORD`, `TOKEN`, `KEY`, `SECRET`, `AUTH`, …) and passwords in
  URLs, but other values are shown, and the owner can allow unmasking them
  (`COLLECTOR_INSPECT_SHOW_SECRETS`). Logs are never masked: reliably cleaning arbitrary text is
  not possible. Containers that keep secrets in labels or innocently named variables, or print
  them to logs, expose them on the dashboard.
- **Search queries and label filters appear in the frontend access log**
  (`docker compose logs frontend`).
- **Docker socket access** remains a powerful privilege of the collector container. A restricted
  Docker API proxy would narrow it further (not implemented).
