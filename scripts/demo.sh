#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage: demo.sh [--skip-build] [--host-planner] [--no-dashboard] TARGET_HOST [HTTP_PORT]

One-command NavGuard demo launcher.

Steps:
  1. Build and deploy aarch64le binaries + target scripts to the QNX target
     (or deploy only with --skip-build).
  2. Start NavGuard on the target over ssh (prompts for qnxuser, then root).
  3. Start the host dashboard and open it in a browser (unless --no-dashboard).

Options:
  --skip-build     Deploy existing build/qnx files without compiling.
  --host-planner   Start the target in host-planner mode (for PX4 SITL).
  --no-dashboard   Skip starting the host dashboard.
  -h, --help       Show this help.

Arguments:
  TARGET_HOST      QNX target hostname or IP (example: <target-host>).
  HTTP_PORT        Local dashboard port (default: 8080).

Environment:
  NG_TARGET_USER   SSH user on the target (default: qnxuser).
EOF
}

skip_build=0
host_planner=0
no_dashboard=0
target_host=""
http_port="8080"

while [ $# -gt 0 ]; do
    case "$1" in
        --skip-build)
            skip_build=1
            shift
            ;;
        --host-planner)
            host_planner=1
            shift
            ;;
        --no-dashboard)
            no_dashboard=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            break
            ;;
        -*)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
        *)
            if [ -z "$target_host" ]; then
                target_host="$1"
            elif [ "$http_port" = "8080" ] && [ "${http_port_set:-0}" -eq 0 ]; then
                http_port="$1"
                http_port_set=1
            else
                echo "error: unexpected argument: $1" >&2
                usage >&2
                exit 1
            fi
            shift
            ;;
    esac
done

while [ $# -gt 0 ]; do
    if [ -z "$target_host" ]; then
        target_host="$1"
    elif [ "${http_port_set:-0}" -eq 0 ]; then
        http_port="$1"
        http_port_set=1
    else
        echo "error: unexpected argument: $1" >&2
        usage >&2
        exit 1
    fi
    shift
done

if [ -z "$target_host" ]; then
    echo "error: TARGET_HOST is required" >&2
    usage >&2
    exit 1
fi

case "$http_port" in
    ''|*[!0-9]*)
        echo "error: HTTP_PORT must be a number: $http_port" >&2
        exit 1
        ;;
esac

SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
TARGET_USER="${NG_TARGET_USER:-qnxuser}"

if [ "$skip_build" -eq 1 ]; then
    echo "==> Deploying existing build/qnx aarch64le binaries to ${TARGET_USER}@${target_host} (skipping build)"
    bash "$REPO_ROOT/qnx/build.sh" --deploy-only "$target_host"
else
    echo "==> Building and deploying to ${TARGET_USER}@${target_host}"
    bash "$REPO_ROOT/qnx/build.sh" --deploy "$target_host"
fi

start_cmd="start"
if [ "$host_planner" -eq 1 ]; then
    start_cmd="start-host-planner"
fi

echo "==> Starting NavGuard on ${target_host} (the target will ask for the ${TARGET_USER} password, then the root password for su)"
ssh -t "${TARGET_USER}@${target_host}" "su -c 'cd /tmp && sh /tmp/run_target.sh stop; sh /tmp/run_target.sh ${start_cmd} && sh /tmp/run_target.sh status'"

if [ "$no_dashboard" -eq 1 ]; then
    echo "==> Dashboard skipped (--no-dashboard). Target is running."
    exit 0
fi

dashboard_url="http://127.0.0.1:${http_port}/"
echo "==> Dashboard: ${dashboard_url}"

open_browser() {
    url="$1"
    if command -v cmd.exe >/dev/null 2>&1; then
        cmd.exe /c start "" "$url" >/dev/null 2>&1 || true
    elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$url" >/dev/null 2>&1 || true
    elif command -v open >/dev/null 2>&1; then
        open "$url" >/dev/null 2>&1 || true
    fi
}

(sleep 2; open_browser "$dashboard_url") &

echo "==> Starting host dashboard (Ctrl+C to stop)"
exec sh "$REPO_ROOT/scripts/run_demo.sh" "$target_host" 47910 "$http_port"
