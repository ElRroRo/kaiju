#!/usr/bin/env bash
# Kaiju: installs itself on the first start, then opens in your browser.
# Run it from a terminal (./start.sh), or double-click start.command on a Mac.
# First start: installs uv (astral.sh, a Python installer) if missing, Python 3.13
# and the packages into .venv. Later starts skip that. Stop with Ctrl+C.
# KAIJU_PORT changes the port; KAIJU_NO_BROWSER=1 starts without opening a browser.
set -euo pipefail
cd "$(dirname "$0")"

for _p in /opt/homebrew/bin /usr/local/bin "$HOME/.local/bin" "$HOME/.cargo/bin" "${XDG_BIN_HOME:-}"; do
  [ -n "$_p" ] && [ -d "$_p" ] && case ":$PATH:" in *":$_p:"*) ;; *) PATH="$_p:$PATH" ;; esac
done
export PATH

PORT="${KAIJU_PORT:-8791}"
URL="http://127.0.0.1:$PORT"

fail() {
  echo ""
  echo "Kaiju could not start: $1" >&2
  if [ -n "${KAIJU_FROM_FINDER:-}" ] && [ -z "${KAIJU_NO_BROWSER:-}" ] && [ -z "${CI:-}" ]; then
    read -r -p "Press Enter to close ..." _ || true
  fi
  exit 1
}

open_browser() {
  [ -n "${KAIJU_NO_BROWSER:-}" ] && { echo "Kaiju is at $URL"; return; }
  if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then open "$URL"
  else echo "Open $URL in your browser."; fi
}

find_uv() {
  local cand
  cand="$(command -v uv 2>/dev/null || true)"
  if [ -n "$cand" ] && [ -x "$cand" ]; then
    echo "$cand"
    return 0
  fi
  for cand in /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" "${XDG_BIN_HOME:-}/uv"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

find_python() {
  local py
  for py in python3.13 python3.12 python3; do
    if command -v "$py" >/dev/null 2>&1; then
      if "$py" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] <= (3, 13) else 1)' >/dev/null 2>&1; then
        command -v "$py"
        return 0
      fi
    fi
  done
  return 1
}

if curl -fs --max-time 2 "$URL/api/health" >/dev/null 2>&1; then
  echo "Kaiju is already running at $URL"; open_browser; exit 0
fi

UV="$(find_uv || true)"
SYS_PY=""
if [ -z "$UV" ]; then
  if command -v curl >/dev/null 2>&1; then
    echo "Installing uv (the Python installer) from astral.sh ..."
    curl -LsSf https://astral.sh/uv/install.sh | sh || true
    UV="$(find_uv || true)"
  fi
fi
if [ -z "$UV" ]; then
  SYS_PY="$(find_python || true)"
  [ -n "$SYS_PY" ] || fail "neither uv nor Python 3.12/3.13 was found. Install uv (https://docs.astral.sh/uv/) or Python 3.13 and run ./start.sh again."
fi

if [ ! -x .venv/bin/python ]; then
  if [ -n "$UV" ]; then
    echo "Creating .venv with Python 3.13 ..."
    if ! "$UV" venv -q -p 3.13 .venv; then
      rm -rf .venv
      fail "the Python virtual environment could not be created in .venv. Check the messages above and run ./start.sh again."
    fi
  else
    echo "Creating .venv with $SYS_PY ..."
    if ! "$SYS_PY" -m venv .venv; then
      rm -rf .venv
      fail "the Python virtual environment could not be created in .venv. Check the messages above and run ./start.sh again."
    fi
  fi
fi
[ -x .venv/bin/python ] || fail "the Python virtual environment could not be set up in .venv. Delete .venv and run ./start.sh again."

if [ ! -f .venv/.installed ] || [ pyproject.toml -nt .venv/.installed ]; then
  echo "Installing the packages (a few minutes the first time) ..."
  if [ -n "$UV" ]; then
    "$UV" pip install -q -p .venv/bin/python -e ".[markets]" || fail "the packages did not install. Read the messages above; on macOS you may need Xcode Command Line Tools (xcode-select --install) on Intel Macs."
  else
    .venv/bin/python -m pip install -q -e ".[markets]" || fail "the packages did not install. Read the messages above; on macOS you may need Xcode Command Line Tools (xcode-select --install) on Intel Macs."
  fi
  touch .venv/.installed
fi

echo "Starting Kaiju at $URL (Ctrl+C stops it) ..."
export KAIJU_PORT="$PORT"
if [ -z "${KAIJU_NO_BROWSER:-}" ]; then
  export KAIJU_OPEN_BROWSER=1
fi
if [ -n "${KAIJU_FROM_FINDER:-}" ]; then
  .venv/bin/python -m kaiju.server || fail "Kaiju stopped with an error. Read the messages above."
else
  exec .venv/bin/python -m kaiju.server
fi
