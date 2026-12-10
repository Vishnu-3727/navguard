#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage: setup_host.sh [-h|--help]

Create a Python 3 virtual environment at .venv/ and install requirements if
requirements.txt or host/requirements.txt is present.
EOF
}

case "${1:-}" in
-h|--help)
    usage
    exit 0
    ;;
"")
    ;;
*)
    usage >&2
    exit 1
    ;;
esac

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
cd -- "$REPO_ROOT"

PYTHON_BIN="${PYTHON:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    PYTHON_BIN="python"
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "error: Python 3 not found on PATH." >&2
    exit 1
fi

if [ ! -d ".venv" ]; then
    "$PYTHON_BIN" -m venv .venv
    echo "created .venv"
else
    echo ".venv already exists"
fi

if [ -x ".venv/bin/python" ]; then
    VENV_PY=".venv/bin/python"
elif [ -x ".venv/Scripts/python.exe" ]; then
    VENV_PY=".venv/Scripts/python.exe"
else
    echo "error: could not locate python inside .venv" >&2
    exit 1
fi

if [ -f "requirements.txt" ]; then
    "$VENV_PY" -m pip install -r requirements.txt
elif [ -f "host/requirements.txt" ]; then
    "$VENV_PY" -m pip install -r host/requirements.txt
else
    echo "no requirements file found (NavGuard host uses Python stdlib only)."
fi

cat <<'EOF'
Next steps:
  1. Run host Python tests:  python -m unittest discover host/tests
  2. Run host C unit tests:  make -C qnx/tests -f Makefile.host test
  3. Build QNX binaries:     ./qnx/build.sh
  4. Start dashboard:        ./scripts/run_demo.sh <target-host>
EOF
