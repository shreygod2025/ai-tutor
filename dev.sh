#!/usr/bin/env bash
set -euo pipefail

cd "$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v node >/dev/null 2>&1; then
  printf '%s\n' 'Node.js 22 (>=22.12) is required. Install Node, then run ./dev.sh again.' >&2
  exit 1
fi
exec node scripts/dev.mjs "$@"
