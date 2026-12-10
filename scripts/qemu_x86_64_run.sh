#!/usr/bin/env bash
# Boot QNX 8.0 x86_64 under QEMU 6.2 TCG (WSL / Linux), deploy x86_64 binaries
# to /tmp, run the 7 target unit tests, start NavGuard, and run fault_runner.py.
#
# How to build the QEMU image on Windows (cmd.exe; mkqnximage does not work from
# Git Bash):
#   call <QNX_SDP>\qnxsdp-env.bat
#   mkdir qnx_qemu_img && cd qnx_qemu_img
#   mkqnximage.bat --type=qemu --arch=x86_64 --ssh-ident=<pubkey path> < nul
# Run mkqnximage.bat in an empty folder with stdin redirected from nul so it
# does not prompt. That produces ifs.bin, disk-qemu, and disk-qemu.vmdk in
# the folder.
#
# Usage:
#   scripts/qemu_x86_64_run.sh <IMAGE_DIR> <KEY> [BUILD_DIR]
#   IMAGE_DIR=/path/to/img KEY=/path/to/id_ed25519 scripts/qemu_x86_64_run.sh

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: qemu_x86_64_run.sh <IMAGE_DIR> <KEY> [BUILD_DIR]

Arguments (or set via environment variables IMAGE_DIR, KEY, BUILD_DIR):
  IMAGE_DIR   mkqnximage output folder holding ifs.bin, disk-qemu, and disk-qemu.vmdk
  KEY         SSH private key whose public half was passed to mkqnximage --ssh-ident
  BUILD_DIR   Directory holding *_x86_64 binaries (default: build/qnx)
EOF
}

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    usage
    exit 0
fi

IMAGE_DIR="${1:-${IMAGE_DIR:-}}"
KEY="${2:-${KEY:-}}"
BUILD_DIR="${3:-${BUILD_DIR:-build/qnx}}"

if [ "$#" -gt 3 ] || [ -z "$IMAGE_DIR" ] || [ -z "$KEY" ]; then
    usage >&2
    exit 1
fi

for cmd in qemu-system-x86_64 ssh scp python3; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "error: required command not found on PATH: $cmd" >&2
        exit 1
    fi
done

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)

case "$IMAGE_DIR" in
    /*) ;;
    *) IMAGE_DIR="$PWD/$IMAGE_DIR" ;;
esac
case "$KEY" in
    /*) ;;
    *) KEY="$PWD/$KEY" ;;
esac
case "$BUILD_DIR" in
    /*) ;;
    *) BUILD_DIR="$REPO_ROOT/$BUILD_DIR" ;;
esac

if [ ! -f "$IMAGE_DIR/ifs.bin" ] || [ ! -f "$IMAGE_DIR/disk-qemu" ] || [ ! -f "$IMAGE_DIR/disk-qemu.vmdk" ]; then
    echo "error: IMAGE_DIR must contain ifs.bin, disk-qemu, and disk-qemu.vmdk: $IMAGE_DIR" >&2
    exit 1
fi
if [ ! -f "$KEY" ]; then
    echo "error: SSH private key not found: $KEY" >&2
    exit 1
fi

shopt -s nullglob
X86_BINS=("$BUILD_DIR"/*_x86_64)
shopt -u nullglob
if [ "${#X86_BINS[@]}" -eq 0 ]; then
    echo "error: no *_x86_64 binaries found in $BUILD_DIR (run ./qnx/build.sh first)" >&2
    exit 1
fi

WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/navguard_qemu.XXXXXX")
CLEANED=0

stop_qemu() {
    if [ -f "$WORK_DIR/qemu.pid" ]; then
        local qpid
        qpid=$(cat "$WORK_DIR/qemu.pid" 2>/dev/null || true)
        if [ -n "$qpid" ] && kill -0 "$qpid" 2>/dev/null; then
            kill -TERM "$qpid" 2>/dev/null || true
            for _i in 1 2 3 4 5; do
                if ! kill -0 "$qpid" 2>/dev/null; then
                    break
                fi
                sleep 0.2
            done
            if kill -0 "$qpid" 2>/dev/null; then
                kill -KILL "$qpid" 2>/dev/null || true
            fi
        fi
    fi
}

cleanup() {
    [ "$CLEANED" -eq 0 ] || return 0
    CLEANED=1
    stop_qemu
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT INT TERM

# Work in a copy of the image so the original IMAGE_DIR stays clean.
cp "$IMAGE_DIR/ifs.bin" "$WORK_DIR/ifs.bin"
cp "$IMAGE_DIR/disk-qemu" "$WORK_DIR/disk-qemu"
cp "$IMAGE_DIR/disk-qemu.vmdk" "$WORK_DIR/disk-qemu.vmdk"

(
    cd "$WORK_DIR"
    qemu-system-x86_64 \
        -accel tcg,thread=multi \
        -smp 2 \
        -m 1G \
        -cpu max \
        -kernel ifs.bin \
        -drive file=disk-qemu.vmdk,if=ide,id=drv0 \
        -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=udp:127.0.0.1:47910-:47910 \
        -device virtio-net-pci,netdev=net0 \
        -object rng-random,filename=/dev/urandom,id=rng0 \
        -device virtio-rng-pci,rng=rng0 \
        -display none \
        -serial file:serial.log \
        -daemonize \
        -pidfile qemu.pid
)

SSH_OPTS=(
    -i "$KEY"
    -o BatchMode=yes
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o ConnectTimeout=5
)

echo "Waiting for sshd in QEMU serial.log ..."
SSHD_SEEN=0
for _i in $(seq 1 180); do
    if [ -f "$WORK_DIR/serial.log" ] && grep -q "sshd" "$WORK_DIR/serial.log"; then
        SSHD_SEEN=1
        break
    fi
    if [ -f "$WORK_DIR/qemu.pid" ]; then
        qpid=$(cat "$WORK_DIR/qemu.pid" 2>/dev/null || true)
        if [ -n "$qpid" ] && ! kill -0 "$qpid" 2>/dev/null; then
            echo "error: QEMU exited before sshd started" >&2
            tail -n 40 "$WORK_DIR/serial.log" >&2 2>/dev/null || true
            exit 1
        fi
    fi
    sleep 0.5
done

if [ "$SSHD_SEEN" -ne 1 ]; then
    echo "error: timed out waiting for sshd in serial.log" >&2
    tail -n 40 "$WORK_DIR/serial.log" >&2 2>/dev/null || true
    exit 1
fi

SSH_READY=0
for _i in $(seq 1 30); do
    if ssh -n -p 2222 "${SSH_OPTS[@]}" root@127.0.0.1 "true" >/dev/null 2>&1; then
        SSH_READY=1
        break
    fi
    sleep 0.5
done

if [ "$SSH_READY" -ne 1 ]; then
    echo "error: sshd did not accept connections on 127.0.0.1:2222" >&2
    tail -n 40 "$WORK_DIR/serial.log" >&2 2>/dev/null || true
    exit 1
fi

STAGE_DIR="$WORK_DIR/stage"
mkdir -p "$STAGE_DIR"
for bin in "${X86_BINS[@]}"; do
    name=$(basename "$bin" _x86_64)
    cp "$bin" "$STAGE_DIR/$name"
    chmod +x "$STAGE_DIR/$name"
done
cp "$REPO_ROOT/scripts/run_target.sh" "$STAGE_DIR/run_target.sh"
chmod +x "$STAGE_DIR/run_target.sh"

echo "Copying x86_64 binaries and run_target.sh to /tmp on QNX target ..."
scp -P 2222 -p "${SSH_OPTS[@]}" "$STAGE_DIR"/* root@127.0.0.1:/tmp/

echo "Running 7 QNX unit tests and starting NavGuard on target ..."
ssh -n -p 2222 "${SSH_OPTS[@]}" root@127.0.0.1 '
set -eu
uname -a
cd /tmp
for t in test_protocol test_validation test_gate test_state_machine test_safety_tick test_estimator test_restart_policy; do
    ./"$t"
done
./run_target.sh start
'

echo "Running fault_runner.py against 127.0.0.1:47910 ..."
cd "$REPO_ROOT"
set +e
python3 host/tests/fault_runner.py --target 127.0.0.1:47910
FAULT_RC=$?
set -e

echo "Stopping QEMU ..."
stop_qemu
exit "$FAULT_RC"
