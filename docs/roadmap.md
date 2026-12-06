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

## After 1.0

In order of priority:

1. **Docker events.** A timeline of what happened: containers started, stopped, crashed, killed by
   OOM, restarted. The API proxy must then allow `GET /events`.
2. **Network and block I/O, PIDs** per container, from Docker stats.
3. **Healthcheck output:** the last healthcheck results of a container (they usually explain why it
   is unhealthy).
4. **Short metrics history with small charts** on the container page: CPU, memory and more for the
   last minutes (e.g. 5 / 30 / 60). Interval and storage to be decided: it is the first data kept
   beyond the latest state.
5. **Settings page** for options that are convenient to change in the browser: theme, time zone,
   scheduled image scans and later others. The dashboard still never writes to the database: it
   sends a settings request through the trigger directory, the collector validates the values and
   stores them. Deployment settings (interval, paths, port) stay in `.env`.
6. **Dark theme:** follows the system setting, can be fixed to light or dark in Settings.
7. **Optional HTTPS reverse proxy (Caddy)** in a separate `docker-compose.proxy.yml`:
   - `https://docker-status-page.internal` with Caddy's own local CA (`tls internal`, the root
     certificate is imported once into the browser or OS), or a real Let's Encrypt certificate for
     an own domain through the DNS-01 challenge;
   - `.internal` (reserved for private use), not `.local`, which belongs to mDNS;
   - Caddy needs no Docker socket (unlike Traefik with Docker labels), so the socket stays with the
     API proxy only; the frontend publishes no port in this mode, only Caddy does;
   - name resolution through `/etc/hosts` or the local DNS; instructions for using an existing
     proxy (Traefik, Nginx Proxy Manager) instead.
   The default stays `127.0.0.1` without a proxy.
8. **Authentication with LDAP / Active Directory**, through the reverse proxy above (forward auth
   with e.g. Authelia or Authentik) or built into the dashboard: to be decided. Required before the
   dashboard may be reachable from other machines.
9. **Image update check.** Show whether a newer image is available in the registry for a
   container's tag (digest comparison); show only, never update.
10. **Image vulnerability scanning** with Trivy:
    - a **Scan** button on the image page and a scheduled scan of all images in use (set in
      Settings); vulnerability counts in the images table and in `/metrics`
      (`docker_status_image_vulnerabilities{severity}`);
    - privileges stay separated: the collector (no internet) exports the image with
      `docker save` into a shared volume (the API proxy must then allow `GET /images/{id}/get`);
      a new always-running `scanner` container (network for the vulnerability database, **no**
      Docker socket) takes the jobs one by one and scans the files
      (`trivy image --input`, as in CI); the collector stores the results and removes the files.
11. **Read-only JSON API** (`/api/containers`, …) for scripts and home dashboards; needs careful
    thought about what it exposes.

## Not planned

- Managing containers (start, stop, remove, exec): the dashboard stays read-only.
- Several Docker hosts, Swarm or Kubernetes.
- Long-term, high-resolution metrics history: use Prometheus with `/metrics` for that.
