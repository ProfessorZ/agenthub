#!/usr/bin/env bash
# Runs every check we run before committing. CI should call this same script.
set -uo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
status=0

run() {
  local dir="$1"
  shift
  echo "==> [$dir] $*"
  if ! (cd "$root/$dir" && "$@"); then
    echo "FAILED: [$dir] $*" >&2
    status=1
  fi
  echo
}

run backend uv run pytest
run backend uv run ruff check .
run backend uv run mypy
run frontend pnpm test
run frontend pnpm typecheck
run frontend pnpm build
run . python3 scripts/package-skills.py --check

exit "$status"
