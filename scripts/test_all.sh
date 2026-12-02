#!/usr/bin/env bash
# Run every project's tests, then the repo-level bundle checks.
set -euo pipefail
cd "$(dirname "$0")/.."
for project in fastna-client fastna-gateway seqscreen; do
  echo "== $project"
  (cd "$project" && python3 -m pytest -q)
done
echo "== repo-level (bundle guards)"
python3 -m pytest -q tests
