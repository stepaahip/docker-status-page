# Releasing

Versions follow [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`. A release is a git
tag `vX.Y.Z` on `main`; there are no release branches.

```mermaid
gitGraph
    commit id: "feature work"
    branch feature-networks
    checkout feature-networks
    commit id: "networks page"
    commit id: "tests"
    checkout main
    merge feature-networks
    branch dependabot-pip
    checkout dependabot-pip
    commit id: "bump fastapi"
    checkout main
    merge dependabot-pip
    commit id: "Release 1.0.0" tag: "v1.0.0"
    branch feature-next
    checkout feature-next
    commit id: "fix"
    checkout main
    merge feature-next
    commit id: "Release 1.0.1" tag: "v1.0.1"
```

- **Feature branches** (`feature/<name>`) are merged into `main` after tests and a check on a live
  host; CI runs on every push to `main`.
- **Dependabot** pull requests are merged on GitHub when CI is green.
- **A release** is a commit on `main` that prepares the version, plus a tag on it.

## How to release

1. In a release commit on `main`:
   - `CHANGELOG.md`: rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and start a new empty
     `## [Unreleased]` above it;
   - `docker-compose.yml`: set the three images (`docker-proxy`, `collector`, `frontend`) to `:X.Y.Z`.
2. Tag and push:

   ```bash
   git commit -am "Release X.Y.Z"
   git tag vX.Y.Z
   git push origin main vX.Y.Z
   ```

3. [`release.yml`](../.github/workflows/release.yml) does the rest:

| Job | What it does |
| --- | --- |
| Verify the tag | The tag is SemVer and on a commit of `main`; `CHANGELOG.md` has the section; `docker-compose.yml` uses this version |
| CI | The whole [CI](development.md#ci): lint, tests, SonarQube, image build and Trivy scan |
| Publish images | Builds the three images for `linux/amd64` and `linux/arm64`, scans every platform with Trivy and only then pushes them to GitHub Container Registry with an SBOM, and signs them with cosign |
| GitHub Release | Creates the release with the `CHANGELOG.md` section, install commands and the image digests, and attaches `docker-compose.yml` and `env.example` (a copy of `.env.example`): users need only these two files, not the source code |

If a job fails before "Publish images", nothing is published: fix the problem, delete the tag
(`git push origin :vX.Y.Z && git tag -d vX.Y.Z`) and tag again. If only the GitHub Release step
failed, use **Re-run failed jobs** instead: the images are already published and a released tag is
never pushed twice.

## Release candidate and checks

Every release starts as a release candidate: the same steps with the tag `vX.Y.Z-rc.N` and the
images in `docker-compose.yml` set to `:X.Y.Z-rc.N` (the `CHANGELOG.md` section may stay
`[Unreleased]`). The final tag `vX.Y.Z` comes only after both checks below pass for the candidate;
if one fails, fix it and publish `-rc.N+1`.

1. **Security checks** of the published candidate images (Docker with Compose and curl needed):

   ```bash
   scripts/rc-checks.sh X.Y.Z-rc.N
   ```

   The script starts a separate copy of the stack (Compose project `dsp-rc`, port `8001`, own
   volumes; a running dashboard is not touched), runs the checks, removes the copy and exits
   with `1` if anything failed. It takes a few minutes, mostly Nuclei.

   | Check | What it proves |
   | --- | --- |
   | Container checks ([`probe.py`](../scripts/rc-checks/probe.py), run inside the collector and frontend; a shell version in the proxy) | Not root, no capabilities, `no_new_privs`, read-only root filesystem, memory and process limits, no setuid programs, no Docker socket; the collector has no internet and the proxy refuses stop, exec, delete and `/info`; the frontend cannot reach the proxy or write the database |
   | [OWASP ZAP](https://www.zaproxy.org/docs/docker/baseline-scan/) baseline | Crawls the dashboard and checks headers, cookies, errors and reflected input; findings accepted on purpose are listed with a reason in [`zap-rules.tsv`](../scripts/rc-checks/zap-rules.tsv), any other warning fails |
   | [Nuclei](https://github.com/projectdiscovery/nuclei) | Known vulnerabilities, exposed files and misconfigurations (medium and higher, without DoS, fuzzing or intrusive templates); any finding fails |

   Without a version, `scripts/rc-checks.sh` builds the images from the checkout first: useful
   before tagging the candidate. The scanner images are pinned in
   `tools/Dockerfile` and updated by Dependabot.
2. **Browser check** of the candidate on a real host: the pages open, logs and inspect load in
   their tab, Settings saves, no errors in the browser console (Content-Security-Policy).

## Image tags

| Release | Tags |
| --- | --- |
| `v1.2.3` | `1.2.3`, `1.2`, `latest` |
| `v1.3.0-rc.1` (pre-release) | `1.3.0-rc.1` only; the GitHub Release is marked as a pre-release |

Images: `ghcr.io/stepaahip/docker-status-page/collector`, `…/frontend` and `…/docker-proxy`. Their OCI labels carry
the version, commit, build date and source repository. A released tag is never pushed again, so
`:1.2.3` always means the same image; the digests in the release notes allow pinning even more
strictly (`image: …@sha256:…`).

A pre-release (`-rc.N`) may use the `[Unreleased]` section of `CHANGELOG.md` as its notes.

## Signatures and SBOM

**Signature (cosign, keyless).** Every released image is signed by digest with
[cosign](https://docs.sigstore.dev/). There is no key to keep secret: the release job gets a
short-lived certificate from Sigstore for its GitHub identity (this repository,
`release.yml`, the tag), and the signature is stored next to the image in GHCR and recorded in
Sigstore's public transparency log. A valid signature proves that the image was built by this
repository's release workflow and has not been changed since:

```bash
cosign verify ghcr.io/stepaahip/docker-status-page/collector:1.0.0 \
  --certificate-identity-regexp '^https://github.com/stepaahip/docker-status-page/.github/workflows/release.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Without cosign installed, the same check runs in its official image (the options after
`verify` stay the same):

```bash
docker run --rm ghcr.io/sigstore/cosign/cosign:v3.1.4 verify \
  ghcr.io/stepaahip/docker-status-page/collector:1.0.0 \
  --certificate-identity-regexp '^https://github.com/stepaahip/docker-status-page/.github/workflows/release.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

**SBOM.** Each image carries a Software Bill of Materials (SPDX): every Debian and Python
package in it, with versions and licenses. It is attached by BuildKit, per platform, and can be
read without pulling the image:

```bash
docker buildx imagetools inspect ghcr.io/stepaahip/docker-status-page/collector:1.0.0 \
  --format '{{ json (index .SBOM "linux/amd64").SPDX }}'
```

Because the attachments live in the registry, GHCR lists a few extra entries next to each image
(platform `unknown/unknown` for the SBOM, and the signature).
