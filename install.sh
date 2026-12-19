#!/usr/bin/env bash
# macOS / Linux wrapper. The real installer is install.py (works on Windows too).
# Usage: bash install.sh [--force] [--profile NAME] [--home PATH] [--no-enable]
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "python3 not found" >&2; exit 1; }
exec "$PY" "$DIR/install.py" "$@"
