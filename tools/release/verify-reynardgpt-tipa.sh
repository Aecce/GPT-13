#!/bin/sh
set -eu

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
exec python3 -I -B "$SCRIPT_DIR/verify_reynardgpt.py" package "$@"
