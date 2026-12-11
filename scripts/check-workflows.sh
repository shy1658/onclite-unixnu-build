#!/usr/bin/env bash
# Local firewall for GitHub Actions workflows.
# Run before every push/upload: scripts/check-workflows.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ACTIONLINT="/c/Users/Administrator/tools/bin/actionlint.exe"
if [[ ! -x "$ACTIONLINT" ]]; then
  if command -v actionlint >/dev/null 2>&1; then
    ACTIONLINT="$(command -v actionlint)"
  else
    echo "actionlint not found. Install actionlint 1.7.12 into C:/Users/Administrator/tools/bin/" >&2
    exit 127
  fi
fi

"$ACTIONLINT" .github/workflows/*.yml
echo "actionlint: OK"
