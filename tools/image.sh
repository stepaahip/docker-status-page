#!/usr/bin/env bash
# Print the pinned image of a checker from tools/Dockerfile, e.g.: tools/image.sh trivy
set -euo pipefail

name="${1:?Usage: tools/image.sh NAME}"
image="$(awk -v name="$name" '$1 == "FROM" && $3 == "AS" && $4 == name { print $2 }' "$(dirname "$0")/Dockerfile")"
if [[ "$image" != *:*@sha256:* ]]; then
  echo "tools/Dockerfile has no pinned image named '$name'" >&2
  exit 1
fi
echo "$image"
