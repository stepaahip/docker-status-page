# Security policy

Docker Status Page is a read-only dashboard for **one trusted host**. It is meant to run on
`127.0.0.1` for the host's owner, not to be exposed to a network as it is.

## Supported versions

Only the latest release (and `main` before the first release) gets security fixes.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting:
**Security → Report a vulnerability** in this repository.

## Security model

- **The Docker socket is mounted only into the Docker API proxy.** The socket gives host-level
  control, and a read-only (`:ro`) mount does not make the Docker API read-only. So a small
  HAProxy container (`docker-proxy`) holds it and passes on only `GET`/`HEAD` requests to the API
  paths the collector uses; starting, stopping, deleting, `exec`, builds, container file access,
  `/info` and everything else get `403` (see
  [docs/architecture.md](docs/architecture.md#docker-api-proxy)). The proxy has no published
  port and logs every denied request.
- **Only the collector can reach the proxy.** They share an internal Compose network
  (`internal: true`): no route to the internet, not reachable from the host or the dashboard.
  Even a compromised collector can only read. Both run as non-root users with all capabilities
  dropped, `no-new-privileges` and a read-only root filesystem.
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
- **Browser security headers** on every response: a strict Content-Security-Policy (only the
  dashboard's own scripts, styles and images; no inline code), no framing by other sites
  (`frame-ancestors 'none'`, `X-Frame-Options: DENY`), `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: same-origin`, a `Permissions-Policy` without camera, microphone or location,
  cross-origin isolation (`Cross-Origin-Opener/Embedder/Resource-Policy`), and `Cache-Control: no-store` for pages, logs and inspect data (static files stay cacheable).
  An OWASP ZAP baseline scan (`zap-baseline.py`) reports no missing headers.
- **SQLite is a file**, never exposed over the network; the dashboard opens it with `mode=ro`.
- **Supply chain:** dependencies are installed from lock files with hashes, base images and
  GitHub Actions are pinned by digest / commit SHA, Dependabot proposes updates weekly, and CI
  scans the images (Trivy), lints the Dockerfiles (Hadolint),
  the whole git history for secrets (gitleaks) and the code (ruff bandit rules, SonarQube Cloud). Released images
  are signed with cosign (keyless) and carry an SBOM; see
  [docs/releasing.md](docs/releasing.md#signatures-and-sbom) for how to verify them.
- **Release candidate checks:** before a final release, `scripts/rc-checks.sh` runs the candidate
  images and checks them from the inside (not root, no capabilities, read-only filesystem, no
  setuid programs, no internet for the collector, the API proxy refuses changes) and from the
  outside (OWASP ZAP baseline, Nuclei); see
  [docs/releasing.md](docs/releasing.md#release-candidate-and-checks).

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
- **Healthcheck output is stored.** Unlike logs and inspect data, the last 5 healthcheck results
  of each container (what the healthcheck command printed, up to 1 KB each) are saved in the
  database and shown on the container page and in "Needs attention". Docker keeps the same output
  and shows it to anyone with `docker inspect`. A healthcheck that prints a secret (for example a
  command line with a password, or a response body with a token) exposes it on the dashboard and in
  the database file; the output is not masked.
- **Search queries and label filters appear in the frontend access log**
  (`docker compose logs frontend`).
- **The Docker API proxy holds the socket.** A vulnerability in HAProxy itself that lets a
  request bypass the allow list would give the collector (and only the collector) full Docker
  access. The proxy image is kept small (Alpine), scanned by Trivy and updated by Dependabot.
- **What the collector may read is still a lot:** container inspect data includes environment
  variables, and logs may contain anything; that is what the dashboard shows (see above).
