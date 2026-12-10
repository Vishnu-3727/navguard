#!/bin/sh
set -eu

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
cd -- "$SCRIPT_DIR"

# Runs on the QNX target as root from /tmp (or any directory).
# Usage: ./run_target.sh start|stop|status

PROCS="safety_rm telemetry_rx supervisor estimator cpu_hog"

is_running() {
    pidin -p "$1" 2>/dev/null | grep -q "$1"
}

cmd_start() {
    for p in safety_rm telemetry_rx supervisor estimator; do
        if is_running "$p"; then
            echo "NavGuard already running ($p is active)."
            exit 0
        fi
    done

    ./safety_rm > /tmp/safety_rm.log 2>&1 &
    rm_pid=$!

    i=0
    while [ "$i" -lt 3 ]; do
        if [ -e /dev/navguard/control ]; then
            break
        fi
        sleep 1
        i=$((i + 1))
    done

    if [ ! -e /dev/navguard/control ]; then
        echo "error: /dev/navguard/control did not appear within 3 s" >&2
        exit 1
    fi

    ./telemetry_rx -K > /tmp/telemetry_rx.log 2>&1 &
    rx_pid=$!

    ./supervisor > /tmp/supervisor.log 2>&1 &
    sup_pid=$!

    echo "started: safety_rm=$rm_pid telemetry_rx=$rx_pid supervisor=$sup_pid"
}

cmd_stop() {
    for p in supervisor telemetry_rx safety_rm estimator cpu_hog; do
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
    cmd_start
    ;;
stop)
    cmd_stop
    ;;
status)
    cmd_status
    ;;
*)
    echo "usage: $0 start|stop|status" >&2
    exit 1
    ;;
esac
