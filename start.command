#!/usr/bin/env bash
# macOS: double-click this file to start Kaiju (it runs start.sh in Terminal).
# Note: if macOS Gatekeeper blocks a ZIP download, run `./start.sh` in Terminal
# or remove quarantine with: xattr -d com.apple.quarantine start.command start.sh
cd "$(dirname "$0")" || exit 1
export KAIJU_FROM_FINDER=1
exec /bin/bash ./start.sh
