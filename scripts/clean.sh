#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage: clean.sh [-h|--help]

Remove QNX build artifacts (build/) and host C test build artifacts
(qnx/tests/build/) only.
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

rm -rf build qnx/tests/build
echo "cleaned build/ and qnx/tests/build/"
