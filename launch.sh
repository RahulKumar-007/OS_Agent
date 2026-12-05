#!/usr/bin/env bash
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ELECTRON_BIN="$SCRIPT_DIR/desktop/node_modules/.bin/electron"

if [ -x "$ELECTRON_BIN" ]; then
    exec "$ELECTRON_BIN" "$SCRIPT_DIR/desktop" --no-sandbox "$@"
else
    echo "Electron not found. Run: cd desktop && npm install"
    exit 1
fi
