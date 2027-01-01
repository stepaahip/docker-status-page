# Roadmap

Each item is discussed before it starts. The history of what is already done is in
[CHANGELOG.md](../CHANGELOG.md).

## Release 1.0

- [x] Code quality and CI: ruff, `pyproject.toml`, GitHub Actions with tests and coverage.
- [x] Dependency pinning: lock files with hashes, base images and actions pinned, Dependabot.
- [x] Security scanning: Trivy (images, Dockerfiles), ruff bandit rules, SonarQube Cloud quality
  gate, `SECURITY.md`.
- [x] Weekly scheduled CI run (Mondays) with the Trivy scan.
- [x] Application version (header, `/metrics`, OCI labels), own logo, `CHANGELOG.md`.
- [x] Release workflow: tag → CI → amd64/arm64 images scanned and pushed to GHCR → GitHub Release.
- [x] Documentation split into a short README and `docs/`.
- [x] Trial release `v1.0.0-rc.1` (private repository): published images pulled and run.
- [x] Image signing with cosign (keyless, GitHub OIDC) and an SBOM attached to every image;
  release files (`docker-compose.yml`, `env.example`); verified with `v1.0.0-rc.2`.
- [x] Make the repository public: social preview image, private vulnerability reporting, protected
  `main` (merge only with green CI), public GHCR packages, Trivy results in the Security tab
  (SARIF), SonarQube and release badges in the README.
- [x] Publish `v1.0.0` (2026-12-04).

## Release 1.2

- [x] Restricted Docker API proxy: the collector talks to a small HAProxy container instead of the
  Docker socket over an internal network; the proxy passes only the read requests the collector
  uses (no start, stop, exec, delete), so even a compromised collector cannot change anything.
  Own image, smoke test in CI against a fake Docker socket.

## Release 1.3 (2026-12-14)

- [x] Settings page: runtime settings (collection interval, log level, disk usage, log size cap,
  auto-refresh, stale warning, theme) changed in the browser without a restart; `.env` stays the
  base, the collector validates and stores the values.
- [x] Colour theme: light (default), dark or following the system setting; footer and About page.
- [x] Healthcheck output: the last healthcheck results of a container (they usually explain why it
  is unhealthy), on the container page and in "Needs attention".
- [x] Docker events: a timeline of what happened (containers created, started, stopped, crashed,
  killed by OOM, restarted, health changes); the API proxy allows `GET /events`.

## Release 1.4 (2026-12-17)

- [x] Network and block I/O, PIDs per container, from Docker stats: container page and `/metrics`.
- [x] Release candidate checks (`scripts/rc-checks.sh`), gitleaks and Hadolint in CI, browser
  security headers.

## Release 1.5 (2026-12-31)

- [x] Internal quality: contract tests between the services, type checks with mypy, memory and
  process limits, checker images updated by Dependabot.
- [x] Short metrics history with small charts on the container page: CPU, memory, network and block
  I/O for the last 5 / 15 / 60 minutes (kept for 1 hour by default, at most 24).

## After 1.0

In order of priority:

1. **Optional HTTPS reverse proxy (Caddy)** in a separate `docker-compose.proxy.yml`:
   - `https://docker-status-page.internal` with Caddy's own local CA (`tls internal`, the root
     certificate is imported once into the browser or OS), or a real Let's Encrypt certificate for
     an own domain through the DNS-01 challenge;
   - `.internal` (reserved for private use), not `.local`, which belongs to mDNS;
   - Caddy needs no Docker socket (unlike Traefik with Docker labels), so the socket stays with the
     API proxy only; the frontend publishes no port in this mode, only Caddy does;
   - name resolution through `/etc/hosts` or the local DNS; instructions for using an existing
     proxy (Traefik, Nginx Proxy Manager) instead.
   The default stays `127.0.0.1` without a proxy.
2. **Authentication with LDAP / Active Directory**, through the reverse proxy above (forward auth
   with e.g. Authelia or Authentik) or built into the dashboard: to be decided. Required before the
   dashboard may be reachable from other machines.
3. **Image update check.** Show whether a newer image is available in the registry for a
   container's tag (digest comparison); show only, never update.
4. **Image vulnerability scanning** with Trivy:
    - a **Scan** button on the image page and a scheduled scan of all images in use (set in
      Settings); vulnerability counts in the images table and in `/metrics`
      (`docker_status_image_vulnerabilities{severity}`);
    - privileges stay separated: the collector (no internet) exports the image with
      `docker save` into a shared volume (the API proxy must then allow `GET /images/{id}/get`);
      a new always-running `scanner` container (network for the vulnerability database, **no**
      Docker socket) takes the jobs one by one and scans the files
      (`trivy image --input`, as in CI); the collector stores the results and removes the files.
5. **Read-only JSON API** (`/api/containers`, …) for scripts and home dashboards; needs careful
    thought about what it exposes.

## Not planned

- Managing containers (start, stop, remove, exec): the dashboard stays read-only.
- Several Docker hosts, Swarm or Kubernetes.
- Long-term, high-resolution metrics history: use Prometheus with `/metrics` for that.
