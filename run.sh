#!/usr/bin/env bash
# Compatibility entry point. All initialization and serve logic lives in
# deploy/run.sh; keep the caller's working directory so relative --config
# paths keep their historical meaning.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if (($# == 0)) && [[ -t 0 && -t 1 ]]; then
    exec "$SCRIPT_DIR/deploy/manage.sh"
fi
exec "$SCRIPT_DIR/deploy/run.sh" "$@"
