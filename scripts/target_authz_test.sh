#!/bin/sh
# Target authorization test: verifies non-root (uid 1000) rejection (EPERM)
# for privileged/state-changing ngctl operations and root reset acceptance.
# Runs on the QNX target as root from /tmp using /tmp/ngctl.

NGCTL="/tmp/ngctl"
DEV_NODE="/dev/navguard/control"
TEST_UID=1000
fails=0

if [ "$(id -u)" -ne 0 ]; then
    printf 'FAIL prereq_root (must run as root, current uid=%s)\n' "$(id -u)"
    exit 1
fi

if [ ! -x "$NGCTL" ]; then
    printf 'FAIL prereq_ngctl (%s not found or not executable)\n' "$NGCTL"
    exit 1
fi

if [ ! -e "$DEV_NODE" ]; then
    printf 'FAIL prereq_dev (%s does not exist)\n' "$DEV_NODE"
    exit 1
fi

one_line() {
    printf '%s' "$1" | tr '\r\n' '  '
}

is_eperm_out() {
    case "$1" in
    *"Operation not permitted"*|*"Operation isn't permitted"*|*"Not owner"*|*"EPERM"*)
        return 0
        ;;
    *)
        return 1
        ;;
    esac
}

is_ealready_out() {
    case "$1" in
    *"Operation already in progress"*|*"already in progress"*|*"EALREADY"*)
        return 0
        ;;
    *)
        return 1
        ;;
    esac
}

is_ok_out() {
    case "$1" in
    *OK*)
        return 0
        ;;
    *)
        return 1
        ;;
    esac
}

check_uid_eperm() {
    label=$1
    shift
    out=$("$NGCTL" -U "$TEST_UID" "$@" 2>&1)
    rc=$?
    if [ "$rc" -ne 0 ] && is_eperm_out "$out"; then
        printf 'PASS %s\n' "$label"
    else
        printf 'FAIL %s (rc=%d out=%s)\n' "$label" "$rc" "$(one_line "$out")"
        fails=$((fails + 1))
    fi
}

check_uid_eperm "uid1000_reset_eperm" reset
check_uid_eperm "uid1000_timing_reset_eperm" timing-reset
check_uid_eperm "uid1000_telem_eperm" telem 80 80 0
check_uid_eperm "uid1000_worker_eperm" worker 1 0
check_uid_eperm "uid1000_hb_eperm" hb

out=$("$NGCTL" reset 2>&1)
rc=$?
if [ "$rc" -eq 0 ] && is_ok_out "$out"; then
    printf 'PASS root_reset_accepted\n'
elif [ "$rc" -ne 0 ] && is_ealready_out "$out"; then
    printf 'PASS root_reset_ealready\n'
else
    printf 'FAIL root_reset (rc=%d out=%s)\n' "$rc" "$(one_line "$out")"
    fails=$((fails + 1))
fi

if [ "$fails" -ne 0 ]; then
    exit 1
fi
exit 0
