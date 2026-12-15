#!/usr/bin/env bash
# Smoke test of the Docker API proxy image: allowed read requests pass, everything else gets 403.
#
# The proxy runs with the same hardening as in docker-compose.yml, but in front of a fake Docker
# socket (stub_docker.py) instead of the real one: nothing on the host can be changed even if a
# rule is wrong. Needs Docker, curl and python3.
#
# Usage: docker-proxy/tests/smoke.sh [IMAGE]   (default: docker-status-page-docker-proxy:local)

set -euo pipefail

IMAGE="${1:-docker-status-page-docker-proxy:local}"
PORT="${SMOKE_PORT:-23750}"
NAME="docker-status-proxy-smoke-$$"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORKDIR="$(mktemp -d)"
STUB_PID=""

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  [[ -n "$STUB_PID" ]] && kill "$STUB_PID" 2>/dev/null || true
  rm -rf "$WORKDIR"
}
trap cleanup EXIT

# 1. Fake Docker socket
python3 "$HERE/stub_docker.py" "$WORKDIR/docker.sock" &
STUB_PID=$!
for _ in $(seq 50); do [[ -S "$WORKDIR/docker.sock" ]] && break; sleep 0.1; done
[[ -S "$WORKDIR/docker.sock" ]] || { echo "stub socket did not appear"; exit 1; }

# 2. The proxy in front of it, hardened like in docker-compose.yml
docker run -d --name "$NAME" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$WORKDIR/docker.sock:/var/run/docker.sock" -p "127.0.0.1:$PORT:2375" "$IMAGE" >/dev/null

for _ in $(seq 50); do
  curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/_ping" 2>/dev/null && break
  sleep 0.2
done

# 3. Requests. --path-as-is: send "/../" exactly as written, curl would normalize it otherwise
ID=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
failures=0
denied=0

expect() {
  local want="$1" method="$2" path="$3" got
  if [[ "$method" == HEAD ]]; then
    got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 --path-as-is -I "http://127.0.0.1:$PORT$path")
  else
    got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 --path-as-is -X "$method" \
      "http://127.0.0.1:$PORT$path")
  fi
  if [[ "$got" == "$want" ]]; then
    echo "ok    $got $method $path"
  else
    echo "FAIL  $got (expected $want) $method $path"
    failures=$((failures + 1))
  fi
  [[ "$want" == 403 ]] && denied=$((denied + 1))
  return 0
}

echo "--- allowed: what the collector reads"
expect 200 GET  "/_ping"
expect 200 HEAD "/_ping"
expect 200 GET  "/version"
expect 200 GET  "/v1.47/version"
expect 200 GET  "/v1.47/containers/json?all=1"
expect 200 GET  "/v1.47/containers/$ID/json?size=1"
expect 200 GET  "/v1.47/containers/${ID:0:12}/json"
expect 200 GET  "/v1.47/containers/$ID/stats?stream=0"
expect 200 GET  "/v1.47/containers/$ID/logs?stdout=1&stderr=1&tail=100"
expect 200 GET  "/v1.47/images/json"
expect 200 GET  "/v1.47/images/sha256:$ID/json"
expect 200 GET  "/v1.47/volumes"
expect 200 GET  "/v1.47/networks"
expect 200 GET  "/v1.47/networks/$ID"
expect 200 GET  "/v1.47/system/df"
expect 200 GET  "/v1.47/events?since=1797000000.000000000&filters=%7B%22type%22%3A%5B%22container%22%5D%7D"

echo "--- denied: changes"
expect 403 POST   "/v1.47/containers/create"
expect 403 POST   "/v1.47/containers/$ID/start"
expect 403 POST   "/v1.47/containers/$ID/stop"
expect 403 POST   "/v1.47/containers/$ID/kill"
expect 403 POST   "/v1.47/containers/$ID/exec"
expect 403 POST   "/v1.47/exec/$ID/start"
expect 403 DELETE "/v1.47/containers/$ID?force=1"
expect 403 DELETE "/v1.47/images/sha256:$ID"
expect 403 POST   "/v1.47/images/create?fromImage=alpine"
expect 403 POST   "/v1.47/build"
expect 403 POST   "/v1.47/volumes/prune"
expect 403 DELETE "/v1.47/networks/$ID"
expect 403 PUT    "/v1.47/containers/$ID/archive?path=/"
expect 403 POST   "/v1.47/containers/json"

echo "--- denied: reads that expose too much"
expect 403 GET "/v1.47/containers/$ID/archive?path=/etc"
expect 403 GET "/v1.47/containers/$ID/export"
expect 403 GET "/v1.47/containers/$ID/attach/ws"
expect 403 GET "/v1.47/images/sha256:$ID/get"
expect 403 GET "/v1.47/info"
expect 403 GET "/v1.47/secrets"
expect 403 GET "/v1.47/plugins"
expect 403 GET "/v1.47/swarm"
expect 403 GET "/v1.47/volumes/some-volume"

expect 403 GET "/v1.47/events/../containers/$ID/archive"

echo "--- denied: path tricks"
expect 403 GET "/v1.47/containers/my-container/json"
expect 403 GET "/v1.47/images/alpine/json"
expect 403 GET "/v1.47/containers/$ID/json/../../../info"
expect 403 GET "/v1.47/containers/$ID/../../secrets"
expect 403 GET "/v1.47/containers%2Fjson"
expect 403 GET "/v1.47/containers/json/"
expect 403 GET "//v1.47/containers/json"

# 4. Only denied requests are logged (option dontlog-normal): one line per 403, nothing for 200
logged=$(docker logs "$NAME" 2>&1 | grep -c ' 403 ' || true)
allowed_logged=$(docker logs "$NAME" 2>&1 | grep -c ' 200 ' || true)
echo "--- log: $logged denied requests logged (expected $denied), $allowed_logged allowed (expected 0)"
if [[ "$logged" != "$denied" || "$allowed_logged" != 0 ]]; then
  docker logs "$NAME" 2>&1 | tail -n 20
  failures=$((failures + 1))
fi

if ((failures > 0)); then
  echo "$failures check(s) failed"
  exit 1
fi
echo "All proxy checks passed"
