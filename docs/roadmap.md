# Roadmap

Each item is discussed before it starts. The history of what is already done is in
[CHANGELOG.md](../CHANGELOG.md).

## Release 1.0

- [x] Code quality and CI: ruff, `pyproject.toml`, GitHub Actions with tests and coverage.
- [x] Dependency pinning: lock files with hashes, base images and actions pinned, Dependabot.
- [x] Security scanning: Trivy (images, Dockerfiles), ruff bandit rules, SonarQube Cloud quality
  gate, `SECURITY.md`.
- [ ] Weekly scheduled CI run with the Trivy scan: verify the first Monday run.
- [x] Application version (header, `/metrics`, OCI labels), own logo, `CHANGELOG.md`.
- [x] Release workflow: tag → CI → amd64/arm64 images scanned and pushed to GHCR → GitHub Release.
- [x] Documentation split into a short README and `docs/`.
- [ ] Trial release `v1.0.0-rc.1` (private repository).
- [ ] Image signing with cosign (keyless, GitHub OIDC) and an SBOM attached to every image.
- [ ] Make the repository public: social preview image, private vulnerability reporting, protected
  `main` (merge only with green CI), public GHCR packages, Trivy results in the Security tab
  (SARIF), SonarQube and release badges in the README.
- [ ] Publish `v1.0.0`.

## After 1.0

In order of priority:

1. **Restricted Docker API proxy.** The collector talks to a small proxy instead of the Docker
   socket; the proxy allows only reading (no start, stop, exec, delete), so even a compromised
   collector cannot change anything.
2. **Authentication with LDAP / Active Directory.** Built into the dashboard or through a reverse
   proxy with LDAP (e.g. Authelia, Authentik): to be decided. Required before the dashboard may be
   reachable from other machines.
3. **Image update check.** Show whether a newer image is available in the registry for a
   container's tag (digest comparison); show only, never update.
4. **Docker events.** A timeline of what happened: containers started, stopped, crashed, killed by
   OOM, restarted.
5. **Network and block I/O, PIDs** per container, from Docker stats.
6. **Healthcheck output:** the last healthcheck results of a container (they usually explain why it
   is unhealthy).
7. **Short metrics history with small charts** on the container page: CPU, memory and more for the
   last minutes (e.g. 5 / 30 / 60). Interval and storage to be decided: it is the first data kept
   beyond the latest state.
8. **Dark theme** following the system setting.
9. **Read-only JSON API** (`/api/containers`, …) for scripts and home dashboards; needs careful
   thought about what it exposes.

## Not planned

- Managing containers (start, stop, remove, exec): the dashboard stays read-only.
- Several Docker hosts, Swarm or Kubernetes.
- Long-term, high-resolution metrics history: use Prometheus with `/metrics` for that.
