#!/usr/bin/env bash
# Pin BOTH refs in one atomic fetch. Do not assemble a mixed/stale pair.
set -euo pipefail
delays=(15 45 90)
for ((attempt=0; ; attempt++)); do
  if git fetch --atomic --no-tags origin +refs/heads/main:refs/remotes/origin/main +refs/heads/generated:refs/remotes/origin/generated; then
    git rev-parse origin/main origin/generated
    exit 0
  fi
  if ((attempt >= 3)); then exit 1; fi
  sleep "${delays[attempt]}"
done
