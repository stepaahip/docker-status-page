#!/usr/bin/env bash
# Security checks of a release candidate against a running, isolated copy of the stack.
#
# Usage:
#   scripts/rc-checks.sh 1.4.0-rc.1   # the published images ghcr.io/stepaahip/docker-status-page/*:1.4.0-rc.1
#   scripts/rc-checks.sh              # images built from this checkout (during development)
#
# What it does:
#   1. Starts the stack under its own Compose project name (dsp-rc) on 127.0.0.1:$RC_PORT
#      (default 8001), with fresh volumes and default settings; the normal stack keeps running.
#   2. Container checks (scripts/rc-checks/probe.py): not root, no capabilities, read-only root
#      filesystem, no setuid programs, no Docker socket; the collector has no internet and the
#      proxy denies changes; the frontend cannot reach the proxy or write the database.
#   3. OWASP ZAP baseline scan of the dashboard (accepted findings: scripts/rc-checks/zap-rules.tsv;
#      any other warning fails).
#   4. Nuclei scan for known vulnerabilities and misconfigurations (medium and above; no DoS,
#      fuzzing or intrusive templates).
#   5. Removes the stack and its volumes, prints a summary; exit code 1 if anything failed.
#
# Needs Docker with the Compose plugin and curl. The proxy of the test stack uses the real
# Docker socket like the normal one; the checks send changing requests only for IDs that do
# not exist.

set -euo pipefail

# Scanner images: tag for people, digest for the exact image (updated by hand)
ZAP_IMAGE="ghcr.io/zaproxy/zaproxy:2.17.1@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c"
NUCLEI_IMAGE="projectdiscovery/nuclei:v3.11.1@sha256:582d5546902e67052097cb2d07296c642d50a1afc5e44623cb038845df9a32eb"

VERSION="${1:-}"
PROJECT="dsp-rc"
PORT="${RC_PORT:-8001}"
URL="http://127.0.0.1:$PORT"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
WORK="$(mktemp -d)"
COMPOSE=(docker compose -p "$PROJECT" -f "$WORK/compose.yml")
SUMMARY=()
FAILED=0

# shellcheck disable=SC2329  # called by the EXIT trap below
cleanup() {
  echo "--- Removing the test stack"
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

result() {  # result PASS|FAIL "check name"
  SUMMARY+=("$1  $2")
  [[ "$1" == PASS ]] || FAILED=1
}

export DOCKER_GID="${DOCKER_GID:-$(stat -c %g /var/run/docker.sock)}"
export DASHBOARD_PORT="$PORT"

# --- 1. Images and the isolated stack -------------------------------------------------------

if [[ -n "$VERSION" ]]; then
  echo "--- Release candidate $VERSION: published images"
  image="ghcr.io/stepaahip/docker-status-page/\\2:$VERSION"
else
  echo "--- No version given: building the images from this checkout"
  (cd "$ROOT" && APP_VERSION="rc-check" docker compose -f docker-compose.yml -f docker-compose.dev.yml build)
  image="docker-status-page-\\2:local"
fi

# A copy of docker-compose.yml without fixed container names (they would clash with the normal
# stack) and with the images to check. Run from $WORK, so the project's .env is not read.
sed -E \
  -e '/^[[:space:]]*container_name:/d' \
  -e "s#(image: )ghcr\.io/stepaahip/docker-status-page/([a-z-]+):[^[:space:]]+#\\1$image#" \
  "$ROOT/docker-compose.yml" > "$WORK/compose.yml"
grep -E '^\s*image: ' "$WORK/compose.yml" | grep -v sqlite

if [[ -n "$VERSION" ]]; then
  "${COMPOSE[@]}" pull docker-proxy collector frontend
fi
echo "--- Starting the test stack on $URL"
"${COMPOSE[@]}" up -d --wait

# The dashboard shows data after the collector's first pass
collected=0
for _ in $(seq 60); do
  page="$(curl -fsS "$URL/" 2>/dev/null || true)"
  if [[ -n "$page" && "$page" != *"No data yet"* ]]; then
    collected=1
    break
  fi
  sleep 1
done
if [[ "$collected" == 1 ]]; then
  result PASS "stack: started, healthy, data collected"
else
  result FAIL "stack: the collector wrote no data within 60 s"
fi

# --- 2. Inside the containers ----------------------------------------------------------------

for service in collector frontend; do
  echo "--- Container checks: $service"
  container="$("${COMPOSE[@]}" ps -q "$service")"
  if docker exec -i "$container" python3 - "$service" < "$HERE/rc-checks/probe.py"; then
    result PASS "container checks: $service"
  else
    result FAIL "container checks: $service"
  fi
done

# The proxy image has no Python: the same basics with busybox
echo "--- Container checks: docker-proxy"
proxy="$("${COMPOSE[@]}" ps -q docker-proxy)"
if docker exec "$proxy" sh -c '
  fail=0
  [ "$(id -u)" != 0 ] && echo "PASS docker-proxy: runs as a non-root user" || { echo "FAIL docker-proxy: runs as root"; fail=1; }
  grep -q "^CapEff:[[:space:]]*0*$" /proc/self/status && echo "PASS docker-proxy: has no Linux capabilities" || { echo "FAIL docker-proxy: has capabilities"; fail=1; }
  grep -q "^NoNewPrivs:[[:space:]]*1" /proc/self/status && echo "PASS docker-proxy: cannot gain privileges" || { echo "FAIL docker-proxy: no_new_privs is off"; fail=1; }
  if touch /rc-probe-write-test 2>/dev/null; then rm -f /rc-probe-write-test; echo "FAIL docker-proxy: root filesystem is writable"; fail=1; else echo "PASS docker-proxy: root filesystem is read-only"; fi
  for limit in memory.max pids.max; do
    value="$(cat /sys/fs/cgroup/$limit 2>/dev/null || echo max)"
    [ "$value" != max ] && echo "PASS docker-proxy: has a limit: $limit = $value" || { echo "FAIL docker-proxy: no limit: $limit"; fail=1; }
  done
  exit $fail
'; then
  result PASS "container checks: docker-proxy"
else
  result FAIL "container checks: docker-proxy"
fi

# --- 3. OWASP ZAP baseline -------------------------------------------------------------------

echo "--- OWASP ZAP baseline scan"
mkdir -p "$WORK/zap"
cp "$HERE/rc-checks/zap-rules.tsv" "$WORK/zap/"
chmod -R a+rwX "$WORK/zap"  # ZAP runs as its own user and writes its working files here
# Exit code: 0 = clean, 1 = FAIL, 2 = WARN (also a failure here), 3 = error
if docker run --rm --network host -v "$WORK/zap:/zap/wrk" "$ZAP_IMAGE" \
  zap-baseline.py -t "$URL" -c zap-rules.tsv; then
  result PASS "OWASP ZAP baseline"
else
  result FAIL "OWASP ZAP baseline (see the WARN/FAIL lines above)"
fi

# --- 4. Nuclei --------------------------------------------------------------------------------

echo "--- Nuclei scan (templates are kept in the Docker volume dsp-rc-nuclei between runs)"
mkdir -p "$WORK/nuclei"
chmod a+rwX "$WORK/nuclei"
nuclei=(docker run --rm --network host -v dsp-rc-nuclei:/root -v "$WORK/nuclei:/out" "$NUCLEI_IMAGE")
# Download or update the templates first: without them Nuclei scans nothing
"${nuclei[@]}" -update-templates -no-color -silent || true
# Nuclei exits 0 with findings too; a nonzero exit means the scan itself failed
nuclei_ok=1
"${nuclei[@]}" -u "$URL" -severity medium,high,critical -etags dos,fuzz,intrusive \
  -disable-update-check -no-color -jsonl -o /out/findings.jsonl -silent -stats -si 30 || nuclei_ok=0
findings=0
[[ -f "$WORK/nuclei/findings.jsonl" ]] && findings=$(grep -c . "$WORK/nuclei/findings.jsonl" || true)
if [[ "$nuclei_ok" == 0 ]]; then
  result FAIL "Nuclei (the scan did not run, see the error above)"
elif [[ "$findings" == 0 ]]; then
  result PASS "Nuclei (no medium or higher findings)"
else
  # One line per finding: template, severity, where
  sed -E 's/.*"template-id":"([^"]*)".*"severity":"([^"]*)".*"matched-at":"([^"]*)".*/  \2  \1  \3/' \
    "$WORK/nuclei/findings.jsonl"
  result FAIL "Nuclei ($findings findings, listed above)"
fi

# --- 5. Summary --------------------------------------------------------------------------------

echo
echo "=== RC checks ${VERSION:-(local build)}"
printf '%s\n' "${SUMMARY[@]}"
if [[ "$FAILED" == 0 ]]; then
  echo "=== All checks passed"
else
  echo "=== Some checks FAILED"
fi
exit "$FAILED"
