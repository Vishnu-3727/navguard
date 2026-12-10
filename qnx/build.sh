#!/usr/bin/env bash
set -eu

deploy_host=""
if [ "${1:-}" = "--deploy" ]; then
    if [ -z "${2:-}" ]; then
        echo "usage: $0 [--deploy HOST]" >&2
        exit 1
    fi
    deploy_host="$2"
elif [ $# -gt 0 ]; then
    echo "usage: $0 [--deploy HOST]" >&2
    exit 1
fi

QNX_SDP="${QNX_SDP:-${HOME}/qnx800}"
if [ -z "${QNX_HOST:-}" ] || [ -z "${QNX_TARGET:-}" ]; then
    if [ -f "$QNX_SDP/qnxsdp-env.sh" ]; then
        # shellcheck disable=SC1091
        source "$QNX_SDP/qnxsdp-env.sh"
    fi
fi

missing=""
if [ -z "${QNX_HOST:-}" ]; then missing="$missing QNX_HOST"; fi
if [ -z "${QNX_TARGET:-}" ]; then missing="$missing QNX_TARGET"; fi
if ! command -v qcc >/dev/null 2>&1; then missing="$missing qcc"; fi
if [ -n "$missing" ]; then
    echo "error: missing QNX toolchain environment:$missing" >&2
    echo "Install QNX SDP 8.0 and source qnxsdp-env.sh (QNX_SDP=$QNX_SDP)." >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

mkdir -p build/qnx

count=0
for ARCH in aarch64le x86_64; do
    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 qnx/hello/hello.c -o build/qnx/hello_$ARCH
    echo "build/qnx/hello_$ARCH"
    count=$((count + 1))

    for TEST in test_protocol test_validation test_gate test_state_machine test_safety_tick test_estimator test_restart_policy; do
        qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/safety_rm -Iqnx/telemetry -Iqnx/estimator -Iqnx/supervisor -Iqnx/tests qnx/common/ng_crc32.c qnx/common/ng_protocol.c qnx/safety_rm/command_gate.c qnx/safety_rm/state_machine.c qnx/safety_rm/safety_tick.c qnx/telemetry/packet_validation.c qnx/estimator/nav_estimator.c qnx/supervisor/restart_policy.c qnx/tests/$TEST.c -o build/qnx/${TEST}_$ARCH -lm
        echo "build/qnx/${TEST}_$ARCH"
        count=$((count + 1))
    done

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/safety_rm qnx/common/ng_crc32.c qnx/common/ng_protocol.c qnx/safety_rm/command_gate.c qnx/safety_rm/state_machine.c qnx/safety_rm/safety_tick.c qnx/safety_rm/safety_rm.c -o build/qnx/safety_rm_$ARCH -lm -lslog2 -lsocket
    echo "build/qnx/safety_rm_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/telemetry -Iqnx/safety_rm qnx/common/ng_crc32.c qnx/common/ng_protocol.c qnx/telemetry/packet_validation.c qnx/telemetry/telemetry_rx.c -o build/qnx/telemetry_rx_$ARCH -lm -lslog2 -lsocket
    echo "build/qnx/telemetry_rx_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/safety_rm -Iqnx/estimator qnx/estimator/nav_estimator.c qnx/estimator/estimator.c -o build/qnx/estimator_$ARCH -lm -lslog2
    echo "build/qnx/estimator_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/safety_rm qnx/tools/ngctl.c -o build/qnx/ngctl_$ARCH
    echo "build/qnx/ngctl_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/safety_rm -Iqnx/supervisor qnx/supervisor/restart_policy.c qnx/supervisor/supervisor.c -o build/qnx/supervisor_$ARCH -lslog2
    echo "build/qnx/supervisor_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 -Iqnx/common -Iqnx/supervisor qnx/guardian/guardian.c -o build/qnx/guardian_$ARCH -lslog2
    echo "build/qnx/guardian_$ARCH"
    count=$((count + 1))

    qcc -Vgcc_nto$ARCH -std=c11 -Wall -Wextra -Werror -O2 qnx/tests/cpu_hog.c -o build/qnx/cpu_hog_$ARCH
    echo "build/qnx/cpu_hog_$ARCH"
    count=$((count + 1))
done

echo "build OK, $count binaries."

if [ -n "$deploy_host" ]; then
    target_user="${NG_TARGET_USER:-qnxuser}"
    for bin in build/qnx/*_aarch64le; do
        name="$(basename "$bin" _aarch64le)"
        ssh "${target_user}@${deploy_host}" "cat > /tmp/${name} && chmod +x /tmp/${name}" < "$bin"
        echo "deployed /tmp/${name} to ${target_user}@${deploy_host}"
    done
fi
