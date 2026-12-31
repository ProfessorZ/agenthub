#!/usr/bin/env bash
# Build a Python wheel and sdist with the web board UI and the skills bundled inside the package.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ui_target="$root/backend/src/agenthub/_ui"
skills_target="$root/backend/src/agenthub/_skills"
out_dir="$root/dist"
skip_frontend=0

for arg in "$@"; do
  case "$arg" in
    --skip-frontend) skip_frontend=1 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

cleanup() {
  rm -rf "$ui_target" "$skills_target"
}
trap cleanup EXIT

if [[ "$skip_frontend" -eq 0 ]]; then
  echo "==> Building frontend board"
  (cd "$root/frontend" && pnpm build)
fi

if [[ ! -f "$root/frontend/dist/index.html" ]]; then
  echo "frontend/dist/index.html not found. Run 'pnpm build' in frontend/ first." >&2
  exit 1
fi

rm -rf "$ui_target" "$skills_target"
mkdir -p "$ui_target" "$skills_target"
cp -R "$root/frontend/dist/." "$ui_target/"
# `agenthub setup` installs these into the agents it connects.
cp -R "$root/skills/." "$skills_target/"

mkdir -p "$out_dir"
echo "==> Building Python distributions into $out_dir"
(cd "$root/backend" && uv build --out-dir "$out_dir")

python3 - "$out_dir" <<'PY'
import sys
import zipfile
from pathlib import Path

out_dir = Path(sys.argv[1])
wheels = sorted(out_dir.glob("agenthub-*.whl"), key=lambda p: p.stat().st_mtime, reverse=True)
if not wheels:
    raise SystemExit("No wheel produced.")
wheel = wheels[0]
with zipfile.ZipFile(wheel) as archive:
    names = set(archive.namelist())
if "agenthub/_ui/index.html" not in names:
    raise SystemExit(f"Bundled UI missing from {wheel.name}!")
if "agenthub/_skills/agenthub/SKILL.md" not in names:
    raise SystemExit(f"Bundled skills missing from {wheel.name}!")
if "agenthub/hosts/opencode_plugin/index.js" not in names:
    raise SystemExit(f"OpenCode plugin missing from {wheel.name}!")
print(f"Verified bundled UI inside {wheel.name} ({sum(n.startswith('agenthub/_ui/') for n in names)} files).")
PY
