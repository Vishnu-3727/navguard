#!/usr/bin/env bash
# Launch PX4 SITL (sihsim_quadx) headless and run the NavGuard closed-loop
# PX4 demo against a QNX target.
#
# Prerequisite: PX4 SITL must already be built in $PX4_DIR:
#   make -C "$PX4_DIR" px4_sitl_default
#
# Usage:
#   TARGET=<target-host>:47910 scripts/px4_sitl_run.sh
#   scripts/px4_sitl_run.sh --target <target-host>:47910 [--out PREFIX] [--px4-dir DIR] [--start-mc]

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: px4_sitl_run.sh [OPTIONS] [TARGET]

Options (or set via environment variables):
  --target HOST:PORT   QNX target host:port (env: TARGET, required)
  --px4-dir DIR        PX4-Autopilot directory (env: PX4_DIR, default: ~/PX4-Autopilot)
  --out PREFIX         Output path prefix for .json/.txt
                       (env: OUT, default: artifacts/target_tests/px4_sitl_run)
  --start-mc           Start mc_rate_control, mc_att_control,
                       mc_hover_thrust_estimator, mc_pos_control explicitly
                       (env: START_MC=1)
  --note TEXT          Report header note (env: NOTE)
  --duration-scale S   Phase duration scale factor (env: DURATION_SCALE, default: 1.0)
  -h, --help           Show this help message

Requires `make px4_sitl_default` already built in PX4_DIR.
EOF
}

PX4_DIR="${PX4_DIR:-$HOME/PX4-Autopilot}"
TARGET="${TARGET:-}"
OUT="${OUT:-artifacts/target_tests/px4_sitl_run}"
START_MC="${START_MC:-0}"
NOTE="${NOTE:-QNX 8.0 target in host-planner mode}"
DURATION_SCALE="${DURATION_SCALE:-1.0}"

while [ "$#" -gt 0 ]; do
    case "$1" in
        --target|-t)
            [ "$#" -ge 2 ] || { echo "error: $1 requires an argument" >&2; exit 1; }
            TARGET="$2"
            shift 2
            ;;
        --px4-dir)
            [ "$#" -ge 2 ] || { echo "error: $1 requires an argument" >&2; exit 1; }
            PX4_DIR="$2"
            shift 2
            ;;
        --out|-o)
            [ "$#" -ge 2 ] || { echo "error: $1 requires an argument" >&2; exit 1; }
            OUT="$2"
            shift 2
            ;;
        --start-mc)
            START_MC=1
            shift
            ;;
        --note)
            [ "$#" -ge 2 ] || { echo "error: $1 requires an argument" >&2; exit 1; }
            NOTE="$2"
            shift 2
            ;;
        --duration-scale)
            [ "$#" -ge 2 ] || { echo "error: $1 requires an argument" >&2; exit 1; }
            DURATION_SCALE="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
        *)
            if [ -z "$TARGET" ]; then
                TARGET="$1"
                shift
            else
                echo "error: unexpected argument: $1" >&2
                usage >&2
                exit 1
            fi
            ;;
    esac
done

PX4_DIR="${PX4_DIR/#\~/$HOME}"

if [ -z "$TARGET" ]; then
    echo "error: TARGET (host:port) is required" >&2
    usage >&2
    exit 1
fi

case "$TARGET" in
    *:*)
        ;;
    *)
        echo "error: TARGET must be host:port (got: $TARGET)" >&2
        exit 1
        ;;
esac

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)

BUILD_DIR="$PX4_DIR/build/px4_sitl_default"
if [ ! -x "$BUILD_DIR/bin/px4" ] || [ ! -d "$BUILD_DIR/etc" ]; then
    echo "error: PX4 SITL build not found at $BUILD_DIR" >&2
    echo "Build it first with: make -C \"$PX4_DIR\" px4_sitl_default" >&2
    exit 1
fi

if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
else
    echo "error: python3 not found on PATH" >&2
    exit 1
fi

mkdir -p "$BUILD_DIR/rootfs"
ROOTFS_DIR=$(mktemp -d "$BUILD_DIR/rootfs/navguard.XXXXXX")
PX4_LOG="$ROOTFS_DIR/px4.log"
PX4_PID=""
CLEANED=0

cleanup() {
    [ "$CLEANED" -eq 0 ] || return 0
    CLEANED=1
    if [ -n "$PX4_PID" ] && kill -0 "$PX4_PID" 2>/dev/null; then
        if [ -x "$BUILD_DIR/bin/px4-shutdown" ]; then
            (cd "$ROOTFS_DIR" && ../../bin/px4-shutdown >/dev/null 2>&1) || true
        fi
        for _i in 1 2 3 4 5; do
            if ! kill -0 "$PX4_PID" 2>/dev/null; then
                break
            fi
            sleep 0.2
        done
        if kill -0 "$PX4_PID" 2>/dev/null; then
            kill -TERM "$PX4_PID" 2>/dev/null || true
            sleep 0.5
        fi
        if kill -0 "$PX4_PID" 2>/dev/null; then
            kill -KILL "$PX4_PID" 2>/dev/null || true
        fi
        wait "$PX4_PID" 2>/dev/null || true
    fi
    if [ -n "${ROOTFS_DIR:-}" ] && [ -d "$ROOTFS_DIR" ]; then
        rm -rf "$ROOTFS_DIR"
    fi
}
trap cleanup EXIT INT TERM

echo "Starting PX4 SITL (sihsim_quadx) in $ROOTFS_DIR ..."
(
    cd "$ROOTFS_DIR"
    PX4_SYS_AUTOSTART=10040 \
    PX4_SIM_MODEL=sihsim_quadx \
    PX4_PARAM_NAV_DLL_ACT=0 \
    PX4_PARAM_COM_RCL_EXCEPT=4 \
    ../../bin/px4 -d ../../etc < /dev/null > "$PX4_LOG" 2>&1
) &
PX4_PID=$!

# Wait up to 60 s for PX4 to print "Ready for takeoff".
READY=0
for _i in $(seq 1 300); do
    if [ -f "$PX4_LOG" ] && grep -q "Ready for takeoff" "$PX4_LOG"; then
        READY=1
        break
    fi
    if ! kill -0 "$PX4_PID" 2>/dev/null; then
        echo "error: PX4 SITL exited before reaching 'Ready for takeoff'" >&2
        if [ -f "$PX4_LOG" ]; then
            tail -n 40 "$PX4_LOG" >&2 || true
        fi
        exit 1
    fi
    sleep 0.2
done

if [ "$READY" -ne 1 ]; then
    echo "error: timed out waiting for PX4 SITL 'Ready for takeoff'" >&2
    if [ -f "$PX4_LOG" ]; then
        tail -n 40 "$PX4_LOG" >&2 || true
    fi
    exit 1
fi

if [ "$START_MC" = "1" ]; then
    for mod in mc_rate_control mc_att_control mc_hover_thrust_estimator mc_pos_control; do
        if [ -x "$BUILD_DIR/bin/px4-${mod}" ]; then
            (cd "$ROOTFS_DIR" && "../../bin/px4-${mod}" start) || true
        fi
    done
fi

VER_OUT=""
if [ -x "$BUILD_DIR/bin/px4-ver" ]; then
    VER_OUT=$(cd "$ROOTFS_DIR" && ../../bin/px4-ver all 2>/dev/null || true)
fi
PX4_VER_LINE=$(printf '%s\n' "$VER_OUT" | sed -n 's/^PX4 version:[[:space:]]*//p' | head -n 1 | sed 's/[[:space:]]*([0-9][0-9]*)[[:space:]]*$//')
if [ -n "$PX4_VER_LINE" ]; then
    PX4_VERSION="PX4 ${PX4_VER_LINE} SIH quadx SITL"
else
    PX4_VERSION="PX4 SIH quadx SITL"
fi

echo "PX4 ready ($PX4_VERSION); running host.sitl.px4_demo -> $TARGET ..."

cd "$REPO_ROOT"
set +e
"$PYTHON_BIN" -m host.sitl.px4_demo \
    --target "$TARGET" \
    --out "$OUT" \
    --px4-version "$PX4_VERSION" \
    --note "$NOTE" \
    --duration-scale "$DURATION_SCALE"
DEMO_RC=$?
set -e

exit "$DEMO_RC"
