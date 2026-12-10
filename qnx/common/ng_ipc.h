#ifndef NG_IPC_H
#define NG_IPC_H

/*
 * Native QNX IPC definitions shared between estimator, supervisor, and
 * telemetry_rx. Portable types only; QNX headers are included only under
 * __QNX__ so host tools and unit tests can include this header if needed.
 *
 * Reply status convention via MsgReply(rcvid, status, ...):
 *   EOK   on success
 *   errno (e.g. ENOSYS, EINVAL) on failure
 */

#include <stdint.h>

#ifdef __QNX__
#include <sys/iomsg.h>
#include <sys/neutrino.h>
#else
#ifndef _PULSE_CODE_MINAVAIL
#define _PULSE_CODE_MINAVAIL 0
#endif
#ifndef _IO_MAX
#define _IO_MAX 0x100
#endif
#endif

/* Registered name_attach / name_open service names. */
#define NG_EST_NAME "navguard_estimator"
#define NG_SUP_NAME "navguard_supervisor"

/* Pulse codes based on _PULSE_CODE_MINAVAIL. */
#define NG_PULSE_TICK       (_PULSE_CODE_MINAVAIL + 0)
#define NG_PULSE_HEARTBEAT  (_PULSE_CODE_MINAVAIL + 1)
#define NG_PULSE_CHILD_EXIT (_PULSE_CODE_MINAVAIL + 2)

/* Explicit pulse priority for unprivileged estimator pulses so priority
 * inheritance (e.g., from telemetry_rx at 30) cannot raise the pulse
 * priority above what the estimator is permitted to send. */
#define NG_HB_PULSE_PRIO 10

/* QNX message type for ng_ipc_cmd_t (above _IO_MAX to avoid io_msg collision). */
#ifdef __QNX__
#define NG_IPC_TYPE ((uint16_t)(_IO_MAX + 0x100))
#else
#define NG_IPC_TYPE ((uint16_t)0x200u)
#endif

typedef struct {
    uint16_t type;
    uint16_t subtype;
    uint32_t cmd;
    uint32_t arg_ms;
} ng_ipc_cmd_t;

enum ng_ipc_cmd_id {
    NG_CMD_EST_FREEZE         = 1u,
    NG_CMD_EST_CRASH          = 2u,
    NG_CMD_EST_NAN            = 3u,
    NG_CMD_EST_INF            = 4u,
    NG_CMD_EST_EXTREME        = 5u,
    NG_CMD_SUP_RESTART_WORKER = 6u,
    NG_CMD_SUP_STRESS_ON      = 7u,
    NG_CMD_SUP_STRESS_OFF     = 8u,
    NG_CMD_SUP_OPERATOR_RESET = 9u,
    NG_CMD_SUP_RM_CRASH       = 10u,
    NG_CMD_EST_STARTUP_HANG   = 11u,
    NG_CMD_SUP_RM_STALL       = 12u
};

#endif /* NG_IPC_H */
