# Images of the checkers used by CI and scripts/rc-checks.sh. This file is never built: it only
# lists them in a form that Dependabot understands, so they are updated like the base images.
# Tag for people, digest for the exact image. Read with: tools/image.sh NAME

# ci.yml, release.yml: vulnerabilities in the images, misconfigurations in the Dockerfiles
FROM aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy
# ci.yml: Dockerfile linter
FROM hadolint/hadolint:v2.17.0@sha256:fcfb13bca1f605f3eb57d6afe57feb3451d1d4cbdfee1d3bdeeb3e7275b0f569 AS hadolint
# ci.yml: secrets in the git history
FROM zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f AS gitleaks
# scripts/rc-checks.sh: scans of the running dashboard (CI does not run them: run the script
# before merging an update)
FROM ghcr.io/zaproxy/zaproxy:2.17.1@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c AS zap
FROM projectdiscovery/nuclei:v3.11.1@sha256:582d5546902e67052097cb2d07296c642d50a1afc5e44623cb038845df9a32eb AS nuclei
