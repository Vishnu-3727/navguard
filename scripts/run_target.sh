#!/bin/sh
set -eu

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
cd -- "$SCRIPT_DIR"

# Runs on the QNX target as root from /tmp (or any directory).
# Usage: ./run_target.sh start|start-host-planner|stop|status

PROCS="guardian safety_rm telemetry_rx supervisor estimator cpu_hog"

is_running() {
    pidin -p "$1" 2>/dev/null | grep -q "$1"
}

cmd_start() {
    host_planner="${1:-0}"
    for p in guardian safety_rm telemetry_rx supervisor estimator; do
        if is_running "$p"; then
            echo "NavGuard already running ($p is active)."
            exit 1
        fi
    done

    if [ "$host_planner" = "1" ]; then
        export NG_HOST_PLANNER=1
    fi

    ./telemetry_rx -K > /tmp/telemetry_rx.log 2>&1 &
    rx_pid=$!

    # The guardian spawns the supervisor, which spawns safety_rm and the
    # estimator; "$PWD/supervisor" matches the binary next to this script.
    ./guardian -s "$PWD/supervisor" > /tmp/guardian.log 2>&1 &
    gd_pid=$!

    i=0
    while [ "$i" -lt 5 ]; do
        if [ -e /dev/navguard/control ]; then
            break
        fi
        sleep 1
        i=$((i + 1))
    done

    if [ ! -e /dev/navguard/control ]; then
        echo "error: /dev/navguard/control did not appear within 5 s" >&2
        exit 1
    fi

    if [ "$host_planner" = "1" ]; then
        echo "started: guardian=$gd_pid telemetry_rx=$rx_pid mode=host-planner"
    else
        echo "started: guardian=$gd_pid telemetry_rx=$rx_pid"
    fi
}

cmd_stop() {
    # guardian first so it cannot respawn the supervisor we are about to slay.
    for p in guardian supervisor telemetry_rx safety_rm estimator cpu_hog; do
        slay -f "$p" >/dev/null 2>&1 || true
    done
    echo "stopped NavGuard processes"
}

cmd_status() {
    for p in $PROCS; do
        echo "=== $p ==="
        pidin -p "$p" 2>/dev/null || true
    done
    echo "=== ngctl status ==="
    ./ngctl status
}

case "${1:-}" in
start)
    cmd_start 0
    ;;
start-host-planner)
    cmd_start 1
    ;;
stop)
    cmd_stop
    ;;
status)
    cmd_status
    ;;
*)
    echo "usage: $0 start|start-host-planner|stop|status" >&2
    exit 1
    ;;
esac
