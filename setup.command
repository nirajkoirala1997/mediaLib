#!/bin/bash
# First-time setup: double-click in Finder, or  ./setup.command [--init] [--config FILE] [options of photolib.install]
#   0. layout   cloned straight into <folder>/photolib/? moved to <folder>/photolib/app/ and started again from there
#   1. Python   photolib/runtime/<platform> (3.12+), e.g. runtime/macos-arm64: from a runtime zip (runtime-zips/, else
#               the published one: Python + packages, no internet needed when it is on the drive), else a venv of
#               python3.12/3.13 from PATH, else a standalone Python via uv. Never touches the system Python, never needs
#               sudo. A flat runtime/
#               made before per-platform folders is kept and used while it works here.
#   2-4 run in Python (photolib.launch setup), the same as setup.bat on Windows:
#   2. packages requirements.txt into photolib/vendor/<platform> (or the flat vendor/ if it is this platform's)
#   3. ffmpeg   checked (videos); a warning only
#   4. photolib.install: config.json + library folder only when asked (else the app's first start asks), downloads (parallel, resumable, or from a
#               bundle zip, or --background), first scan when asked for ("scan": true)
# --data PATH  the photolib data folder lives elsewhere (another drive, a local folder): sets PHOTOLIB_DATA.
# --remember   with --data (or PHOTOLIB_DATA): also write library-location.json next to app/, so a plain
#              ./run.command finds that library afterwards, no PHOTOLIB_DATA needed.
#              runtime/ and vendor/ always stay next to app/ (a local disk: no exFAT symlink or noexec trouble).
# Settings: photolib/setup.json if there (`--init` writes one to edit), else upload-first defaults, no questions
# (--interactive asks). Safe to run again: every step skips what is already done.
# Works with macOS bash 3.2 and Linux (Ubuntu 22.04+).
set -euo pipefail

APP="$(cd "$(dirname "$0")" && pwd)"
ORIG_PWD="$PWD"
STOP_AFTER="${PHOTOLIB_SETUP_STOP_AFTER:-}"      # tests: layout | runtime | packages
say() { printf '%s\n' "$*"; }
die() { printf 'photolib setup: %s\n' "$*" >&2; exit 1; }

# ---------- 0. layout ----------
if [[ "$(basename "$APP")" == "photolib" && -f "$APP/photolib/install.py" && -f "$APP/run.command" ]]; then
  [[ -e "$APP/app" ]] && die "$APP looks like the repository but $APP/app already exists; move one of them away"
  PARENT="$(dirname "$APP")"
  TMP="$PARENT/.photolib-move.$$"
  say "Layout: the repository is in $APP; moving it to $APP/app (the data lives next to it in $APP)."
  mv "$APP" "$TMP"
  mkdir "$APP"
  mv "$TMP" "$APP/app"
  cd "$ORIG_PWD" 2>/dev/null || cd "$APP"
  exec /bin/bash "$APP/app/setup.command" "$@"
fi
BASE="$(dirname "$APP")"
say "Layout: app $APP, data folder $BASE"
[[ "$STOP_AFTER" == layout ]] && exit 0

# Relative paths given to us are relative to where we were started; photolib.install runs in $BASE.
ARGS=()
INIT=0
REMEMBER=0
want_path=0
want_data=0
abspath() { if [[ "$1" == /* ]]; then printf '%s\n' "$1"; else printf '%s\n' "$ORIG_PWD/$1"; fi; }
for arg in "$@"; do
  if [[ $want_data == 1 ]]; then PHOTOLIB_DATA="$(abspath "$arg")"; export PHOTOLIB_DATA; want_data=0; continue; fi
  if [[ $want_path == 1 && "$arg" != /* ]]; then arg="$ORIG_PWD/$arg"; fi
  want_path=0
  case "$arg" in
    --data) want_data=1; continue ;;
    --data=*) PHOTOLIB_DATA="$(abspath "${arg#*=}")"; export PHOTOLIB_DATA; continue ;;
    --remember) REMEMBER=1; continue ;;
    --config|--bundle|--pack-bundle) want_path=1 ;;
    --config=*|--bundle=*|--pack-bundle=*)
      k="${arg%%=*}"; v="${arg#*=}"
      if [[ "$v" != /* ]]; then arg="$k=$ORIG_PWD/$v"; fi ;;
    --init) INIT=1 ;;
  esac
  ARGS+=("$arg")
done
[[ $want_data == 1 ]] && die "--data needs a folder"
DATA="${PHOTOLIB_DATA:-}"
if [[ -n "$DATA" ]]; then
  [[ -d "$(dirname "$DATA")" ]] || die "--data $DATA: the folder holding it doesn't exist"
  say "Data folder: $DATA (PHOTOLIB_DATA)"
fi
[[ $REMEMBER == 1 && -z "$DATA" ]] && die "--remember needs --data PATH (or PHOTOLIB_DATA)"
cd "$BASE"

# ---------- --init: no Python needed ----------
if [[ $INIT == 1 ]]; then
  SJ="${DATA:-$BASE}/setup.json"
  if [[ -f "$SJ" ]]; then
    say "setup.json already there, kept: $SJ"
  else
    mkdir -p "$(dirname "$SJ")"
    cp "$APP/setup.example.json" "$SJ"
    say "wrote $SJ"
    say "Edit it (README \"Setup\"), then run setup.command again."
  fi
  exit 0
fi

# ---------- 1. Python in photolib/runtime/<platform> ----------
case "$(uname -s)" in Darwin) OS=macos ;; Linux) OS=linux ;; *) OS="$(uname -s | tr '[:upper:]' '[:lower:]')" ;; esac
case "$(uname -m)" in x86_64|amd64) ARCH=x64 ;; aarch64|arm64) ARCH=arm64 ;; *) ARCH="$(uname -m)" ;; esac
TAG="$OS-$ARCH"                                   # the same names as photolib.launch.platform_tag
RT="$BASE/runtime/$TAG"
PY="$RT/bin/python3"
py_ok() { [[ -x "$1" ]] && "$1" -c 'import sys; sys.exit(sys.version_info < (3, 12))' >/dev/null 2>&1; }

# A runtime zip (photolib.runtimezip): Python + packages for this platform, made by CI. First the one kept in
# runtime-zips/ (offline), else the release for these requirements (then kept in runtime-zips/ for next time).
REQ_ID="$( { sha256sum "$APP/requirements.txt" 2>/dev/null || shasum -a 256 "$APP/requirements.txt"; } | cut -c1-12)"
ZIPNAME="photolib-runtime-$TAG-$REQ_ID.zip"
RUNTIME_URL="${PHOTOLIB_RUNTIME_URL:-https://github.com/nirajkoirala1997/mediaLib/releases/download}"

unzip_to() {   # zip folder: bsdtar (macOS) first; GNU tar (Linux) can't read zips, so unzip or python3 there
  mkdir -p "$2"
  tar -xf "$1" -C "$2" 2>/dev/null && return 0
  rm -rf "$2"; mkdir -p "$2"
  command -v unzip >/dev/null && unzip -qo "$1" -d "$2" && return 0
  rm -rf "$2"; mkdir -p "$2"
  command -v python3 >/dev/null && python3 -m zipfile -e "$1" "$2" && return 0   # loses modes: chmod below
  return 1
}

runtime_from_zip() {
  local zip="$BASE/runtime-zips/$ZIPNAME" tmp
  if [[ ! -f "$zip" ]]; then
    [[ -n "${PHOTOLIB_NO_RUNTIME_DOWNLOAD:-}" ]] && return 1
    say "Python: no $zip; trying the published one (about 100-200 MB)"
    mkdir -p "$BASE/runtime-zips"
    if ! download "$RUNTIME_URL/runtime-$REQ_ID/$ZIPNAME" "$zip.part" 2>/dev/null; then
      rm -f "$zip.part"
      say "  none (offline, or not published for these requirements)"
      return 1
    fi
    mv "$zip.part" "$zip"
  fi
  say "Python: unpacking $zip"
  tmp="$BASE/runtime/.unzip.$$"
  rm -rf "$tmp"
  if ! unzip_to "$zip" "$tmp" || [[ ! -d "$tmp/runtime/$TAG/bin" ]]; then
    rm -rf "$tmp"; say "  could not unpack it"; return 1
  fi
  chmod -R u+rwX "$tmp"
  chmod +x "$tmp/runtime/$TAG/bin/"* 2>/dev/null || true
  if [[ "$OS" == macos ]]; then xattr -dr com.apple.quarantine "$tmp" 2>/dev/null || true; fi   # Gatekeeper
  mv "$tmp/runtime/$TAG" "$RT"
  if [[ ! -e "$BASE/vendor/$TAG" && -d "$tmp/vendor/$TAG" ]]; then   # else photolib.launch refreshes it from the zip
    mkdir -p "$BASE/vendor"
    mv "$tmp/vendor/$TAG" "$BASE/vendor/$TAG"
  fi
  rm -rf "$tmp"
  py_ok "$PY" && return 0
  say "  the Python in it doesn't run here; trying the next way"
  rm -rf "$RT"
  return 1
}

runtime_from_path() {
  local name cand
  for name in python3.12 python3.13 python3; do
    cand="$(command -v "$name" 2>/dev/null || true)"
    [[ -z "$cand" ]] && continue
    if [[ "$name" == python3 && "$cand" == /usr/bin/python3 ]]; then continue; fi   # the system's: never used
    py_ok "$cand" || continue
    say "Python: making $RT from $cand ($("$cand" --version 2>&1))"
    if "$cand" -m venv "$RT" >/dev/null 2>&1 && py_ok "$PY"; then return 0; fi
    rm -rf "$RT"
    if "$cand" -m venv --copies "$RT" >/dev/null 2>&1 && py_ok "$PY"; then return 0; fi
    rm -rf "$RT"
    say "  $cand can't make a venv here (Ubuntu: python3.12-venv missing?); trying the next way"
  done
  return 1
}

download() {   # url file
  if command -v curl >/dev/null; then curl -fsSL --retry 3 -o "$2" "$1"
  elif command -v wget >/dev/null; then wget -q -O "$2" "$1"
  else return 1; fi
}

find_uv() {
  local uv
  uv="$(command -v uv 2>/dev/null || true)"
  if [[ -n "$uv" ]]; then printf '%s\n' "$uv"; return 0; fi
  if [[ -x "$BASE/tools/uv/uv" ]]; then printf '%s\n' "$BASE/tools/uv/uv"; return 0; fi
  return 1
}

runtime_from_uv() {
  local uv tmp inst found
  if ! uv="$(find_uv)"; then
    say "Python: getting uv (a single program, into $BASE/tools/uv; no sudo, shell profile untouched)"
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/photolib-uv.XXXXXX")"
    download "https://astral.sh/uv/install.sh" "$tmp/install.sh" || { rm -rf "$tmp"; return 1; }
    # UV_UNMANAGED_INSTALL: just the binary into that folder (no receipt, no PATH or profile changes)
    env UV_UNMANAGED_INSTALL="$BASE/tools/uv" UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh "$tmp/install.sh" >/dev/null \
      || { rm -rf "$tmp"; return 1; }
    rm -rf "$tmp"
    uv="$(find_uv)" || return 1
  fi
  say "Python: downloading a standalone Python 3.12 with $uv"
  inst="$BASE/.runtime-download.$$"
  rm -rf "$inst"
  # everything inside $inst: no python3.12 links in ~/.local/bin, no cache in ~/.cache
  UV_PYTHON_INSTALL_DIR="$inst" UV_PYTHON_BIN_DIR="$inst/bin" UV_CACHE_DIR="$inst/.cache" UV_NO_CONFIG=1 \
    "$uv" python install 3.12 >/dev/null 2>&1 || { rm -rf "$inst"; return 1; }
  found=""
  for d in "$inst"/cpython-3.12*; do
    [[ -L "$d" ]] && continue                    # uv adds a cpython-3.12-<platform> link to the real folder
    if [[ -x "$d/bin/python3" ]]; then found="$d"; break; fi
  done
  [[ -z "$found" ]] && { rm -rf "$inst"; return 1; }
  mv "$found" "$RT"
  rm -rf "$inst"
  find "$RT/lib" -maxdepth 2 -name EXTERNALLY-MANAGED -exec rm -f {} + 2>/dev/null || true   # our own copy
  py_ok "$PY"
}

if ! py_ok "$PY" && [[ ! -e "$RT" ]] && py_ok "$BASE/runtime/bin/python3"; then
  RT="$BASE/runtime"; PY="$RT/bin/python3"         # a flat runtime/ from before per-platform folders, working here
fi
if py_ok "$PY"; then
  say "Python: $("$PY" --version 2>&1) in $RT (kept)"
else
  mkdir -p "$BASE/runtime"                         # never touch a flat runtime/ that doesn't run here: another OS's
  if [[ -e "$RT" || -L "$RT" ]]; then
    OLD="$RT.old-$(date +%Y%m%d-%H%M%S)"
    say "Python: $RT is not a working Python 3.12+; moved aside to $OLD"
    mv "$RT" "$OLD"
  fi
  runtime_from_zip || runtime_from_path || runtime_from_uv || die "could not make $RT. Install Python 3.12+ (Mac: python.org or brew;
  Ubuntu: sudo apt install python3.12-venv, or install uv) and run setup again."
  say "Python: $("$PY" --version 2>&1) in $RT"
fi
if ! "$PY" -m pip --version >/dev/null 2>&1; then
  "$PY" -m ensurepip --default-pip >/dev/null 2>&1 || true
fi

# ---------- --remember: library-location.json next to app/ ----------
remembered=0
if [[ $REMEMBER == 1 ]]; then
  if [[ "$(cd "$(dirname "$DATA")" && pwd)/$(basename "$DATA")" == "$BASE" ]]; then
    say "Remember: $DATA is next to app/ already; nothing to write"
  else
    # db.remember refuses under PHOTOLIB_DATA (side servers, tests), so the chosen folder is passed as an argument.
    env -u PHOTOLIB_DATA PYTHONPATH="$APP" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 "$PY" -c \
      'import sys; from photolib import db; sys.exit(0 if db.remember(sys.argv[1], force=True) else 1)' "$DATA" \
      || die "could not write $BASE/library-location.json"
    say "Remember: wrote $BASE/library-location.json -> $DATA"
    remembered=1
  fi
fi
[[ "$STOP_AFTER" == runtime ]] && exit 0

# ---------- 2-4. packages, ffmpeg, photolib.install: in Python, the same on every OS ----------
status=0
PYTHONPATH="$APP" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 "$PY" -m photolib.launch setup ${ARGS[@]+"${ARGS[@]}"} || status=$?
[[ $status == 0 ]] || exit $status
if [[ -n "$DATA" ]]; then
  say ""
  if [[ $remembered == 1 ]]; then
    say "Done. Start photolib with:  $APP/run.command   (it finds $DATA by itself)"
  else
    say "Done. Start photolib with:  PHOTOLIB_DATA=\"$DATA\" $APP/run.command"
    say "      (or run setup again with --data \"$DATA\" --remember, then run.command needs nothing)"
  fi
fi
