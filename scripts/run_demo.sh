#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage: run_demo.sh <target-host> [udp-port] [http-port] [target-label]

Start the NavGuard ground-control dashboard on the host pointing at the QNX
target. Defaults: udp-port=47910, http-port=8080 (binds 127.0.0.1; pass
--http-host to host.dashboard.server to override).
EOF
}

case "${1:-}" in
""|-h|--help)
    usage
    [ "${1:-}" = "" ] && exit 1
    exit 0
    ;;
esac

TARGET_HOST="$1"
UDP_PORT="${2:-47910}"
HTTP_PORT="${3:-8080}"
TARGET_LABEL="${4:-}"

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
cd -- "$REPO_ROOT"

if [ -x ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
elif [ -x ".venv/Scripts/python.exe" ]; then
    PYTHON_BIN=".venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
else
    PYTHON_BIN="python"
fi

if [ -n "$TARGET_LABEL" ]; then
    exec "$PYTHON_BIN" -m host.dashboard.server \
        --target "${TARGET_HOST}:${UDP_PORT}" \
        --port "${HTTP_PORT}" \
        --target-label "${TARGET_LABEL}"
else
    exec "$PYTHON_BIN" -m host.dashboard.server \
        --target "${TARGET_HOST}:${UDP_PORT}" \
        --port "${HTTP_PORT}"
fi
