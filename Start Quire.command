#!/bin/bash
# Starts Quire on a Mac. The first run sets up its own Python environment in your home folder.
APP="$(cd "$(dirname "$0")" && pwd)"
HOMEDIR="$HOME/.quire"
ENVDIR="$HOMEDIR/env"
PY="$ENVDIR/bin/python"
STAMP="$ENVDIR/installed.txt"

ready() {
  cmp -s "$APP/requirements.txt" "$STAMP" && "$PY" -c "import pip" >/dev/null 2>&1
}

stop() {
  echo
  echo "$1"
  [ -t 0 ] && read -r -p "Press Return to close."
  exit 1
}

# The Python in /usr/bin is too old, and on a new Mac only offers to install Apple's developer tools.
usable() {
  case "$1" in /usr/bin/*) return 1 ;; esac
  [ -x "$1" ] && "$1" -c "import sys, venv, ensurepip; sys.exit(not (3, 11) <= sys.version_info < (3, 15))" >/dev/null 2>&1
}

find_python() {
  local v p
  for v in 3.14 3.13 3.12 3.11 3; do
    for p in "/Library/Frameworks/Python.framework/Versions/$v/bin/python$v" "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v"; do
      usable "$p" && echo "$p" && return
    done
  done
  while read -r p; do
    usable "$p" && echo "$p" && return
  done < <(type -ap python3.14 python3.13 python3.12 python3.11 python3)
}

# Without a Python to use, Quire fetches its own into its folder. Nothing is installed for the whole computer.
fetch_python() {
  local name version system sum url uv new tools="$HOMEDIR/tools"
  while read -r name version system sum url; do
    [ "$name $system" = "uv mac-$(uname -m)" ] && break
  done <"$APP/quire/programs.txt"
  [ -n "$url" ] || return 1
  uv="$tools/uv-$version/uv"
  if [ ! -x "$uv" ]; then
    mkdir -p "$tools" && new="$(mktemp -d "$tools/new-XXXXXX")" || return 1
    curl -fsSL --retry 3 -o "$new/uv.tar.gz" "$url" && echo "$sum  $new/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 &&
      mkdir "$new/out" && tar -xzf "$new/uv.tar.gz" -C "$new/out" --strip-components 1 &&
      [ ! -e "$tools/uv-$version" ] && mv "$new/out" "$tools/uv-$version"
    rm -rf "$new"
  fi
  [ -x "$uv" ] || return 1
  export UV_PYTHON_INSTALL_DIR="$HOMEDIR/python" UV_PYTHON_INSTALL_BIN=0
  "$uv" python install -q --no-config 3.12 >&2 && "$uv" python find --no-config --system --managed-python 3.12
}

setup() {
  local base
  base="$(find_python)"
  [ -n "$base" ] || { "$PY" -c "import pip" >/dev/null 2>&1 && base="$PY"; }
  if [ -z "$base" ]; then
    echo "Fetching Python. This Mac doesn't have one that Quire can use."
    base="$(fetch_python)" && usable "$base" || stop "Quire couldn't fetch the Python it needs. Check your internet connection and run this again."
  fi
  # The lock lasts as long as this window has the file open, so that a second start can't get in its way.
  exec 9>"$HOMEDIR/setup.lock"
  "$base" -c "import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)" 2>/dev/null ||
    stop "Quire is already being set up in another window. It opens there when that finishes."
  if ! ready; then
    echo "Setting up Quire. This happens once, needs the internet and takes a minute or two."
    # An environment that was half made, or whose Python has been removed, is made again.
    "$PY" -c "import pip, sys; sys.exit(sys.version_info < (3, 11))" >/dev/null 2>&1 || rm -rf "$ENVDIR"
    [ -x "$PY" ] || "$base" -m venv "$ENVDIR" || stop "Setup didn't finish. Quire couldn't make its folder $ENVDIR."
    "$PY" -m pip install --disable-pip-version-check -q -r "$APP/requirements.txt" ||
      stop "Setup didn't finish. Check your internet connection and run this again."
    cp "$APP/requirements.txt" "$STAMP"
    # Covers for the guide that opens the first time. Quire starts without them too.
    (cd "$APP" && "$PY" -m quire.classics) >/dev/null 2>&1 || true
  fi
  exec 9>&-
}

mkdir -p "$HOMEDIR"
ready || setup

for a in "$@"; do
  case "$a" in
    # This window stays open: closing it stops Quire.
    --browser | --no-open | --help | -h) exec "$PY" "$APP/start_quire.py" "$@" ;;
  esac
done

# Quire.app gives Quire its own name and icon in the Dock, and doesn't need this window.
if (cd "$APP" && "$PY" -m quire.mac) && open -n "$HOMEDIR/Quire.app" --args --from "$PWD" "$PATH" "$@"; then
  echo "Quire is opening in a window of its own. You can close this one."
else
  nohup "$PY" "$APP/start_quire.py" "$@" >/dev/null 2>&1 &
fi
