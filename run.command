#!/bin/bash
# The only entry point. Double-click in Finder, or: ./run.command [module] [args]
# Works from both copies (see README): the SSD (photolib/app) and the Mac (photolib.nosync/app).
# Python comes from runtime/<platform> + vendor/<platform> (or the flat runtime/ + vendor/) next to app/. The data is found by photolib/db.py:
# next to the code on the SSD, or under /Volumes when running from the Mac.
set -euo pipefail
APP="$(cd "$(dirname "$0")" && pwd)"
BASE="$(dirname "$APP")"
cd "$BASE"                              # so relative paths like `-s app/tests` work as they always have
case "$(uname -s)" in Darwin) OS=macos ;; Linux) OS=linux ;; *) OS="$(uname -s | tr '[:upper:]' '[:lower:]')" ;; esac
case "$(uname -m)" in x86_64|amd64) ARCH=x64 ;; aarch64|arm64) ARCH=arm64 ;; *) ARCH="$(uname -m)" ;; esac
TAG="$OS-$ARCH"                         # runtime/<TAG> and vendor/<TAG>: one drive, a copy per platform (setup.command)
PY="$BASE/runtime/$TAG/bin/python3"
[[ -x "$PY" ]] || PY="$BASE/runtime/bin/python3"          # flat runtime/ from before per-platform folders
if [[ ! -x "$PY" ]]; then              # no bundled runtime/: use python3 from PATH (see README "Setup")
  PY="$(command -v python3 || true)"
  if [[ -z "$PY" ]]; then
    echo "photolib: no Python. Put a bundled runtime/ next to app/, or install Python 3.12+ (README \"Setup\")." >&2
    exit 1
  fi
fi
VENDOR="$BASE/vendor/$TAG"
[[ -d "$VENDOR" ]] || VENDOR="$BASE/vendor"
export PYTHONPATH="$APP:$VENDOR"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
if [[ $# -gt 0 ]]; then exec "$PY" -m "$@"; fi

# Already running? Just open the browser (idempotent double-click).
PORT="${PHOTOLIB_PORT:-8765}"
if curl -s -o /dev/null -m 1 "http://127.0.0.1:$PORT/api/storage" 2>/dev/null; then   # any answer: it's up (even waiting for the drive)
  # Not `command -v open`: on Ubuntu that can be openvt.
  if [[ "$OS" == macos ]]; then open "http://127.0.0.1:$PORT/"
  elif command -v xdg-open >/dev/null && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then xdg-open "http://127.0.0.1:$PORT/" >/dev/null 2>&1 || true
  else echo "photolib is already running: http://127.0.0.1:$PORT/"; fi
  exit 0
fi
exec "$PY" -m photolib.launch            # runs the server; starts it again when it restarts (drive lost or found)
