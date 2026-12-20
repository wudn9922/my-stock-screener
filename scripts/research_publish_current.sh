#!/usr/bin/env bash
# Both passes and both storage modes use the same pre-publication guard.
set -euo pipefail
guard() {
  local code=0
  python scripts/research_publication_guard.py || code=$?
  if [[ "$code" == 75 ]]; then exit 0; fi   # no overlay or publish
  if [[ "$code" != 0 ]]; then exit "$code"; fi
}
overlay() {
  python scripts/research_publish.py overlay --dest docs/report/research --artifacts "$ARTIFACTS"
}
git fetch --no-tags --depth=1 origin "$SOURCE_SHA"
if [[ "${GENERATED_BRANCH_MODE:-}" == 1 ]]; then
  git fetch origin main
  guard
  overlay
  python scripts/generated_branch.py publish research
else
  git config user.name 'github-actions[bot]'
  git config user.email 'github-actions[bot]@users.noreply.github.com'
  for attempt in 1 2 3; do
    git fetch origin main
    git reset --hard origin/main
    guard
    overlay
    git add docs/report/research data docs/report/kline-corrections.json
    if [ -f docs/report/kline-quarantine.json ]; then git add docs/report/kline-quarantine.json; fi
    if [ -d docs/report/kline-correction-events ]; then git add -A -- docs/report/kline-correction-events; fi
    if git diff --cached --quiet; then
      echo 'No research data changes; no commit or Pages deployment.'
      exit 0
    fi
    git commit -m 'Refresh research public data'
    if git push origin HEAD:main; then exit 0; fi
    sleep $((attempt * 5))
  done
  exit 1
fi
