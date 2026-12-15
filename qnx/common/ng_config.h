#ifndef NG_CONFIG_H
#define NG_CONFIG_H

/*
 * Safety-core thresholds: the single source of truth for every timing and
 * quality limit in the plan's Fixed values table.
 *
 * Times are uint64_t nanoseconds from a monotonic clock. "Stale" means the
 * age is strictly greater than the threshold: exactly 500 ms of telemetry is
 * fresh, 501 ms is stale.
 */

#include <stdint.h>

#include "ng_ipc.h"

#define NG_MS_TO_NS(ms) ((uint64_t)(ms) * 1000000ull)

/* Telemetry older than 500 ms -> FAILSAFE. */
#define NG_TELEM_STALE_NS NG_MS_TO_NS(500u)

/* Geofence (horizontal distance from home origin 0,0 and altitude ceiling). */
#define NG_FENCE_RADIUS_M        40.0f
#define NG_FENCE_ALT_MAX_M       30.0f
#define NG_FENCE_REENTRY_MARGIN_M 5.0f

/* Sender timestamp freshness: a packet whose sender clock is more than
 * 500 ms behind the last accepted packet is stale (microseconds, because the
 * wire header carries t_us). Exactly 500 ms is still fresh. */
#define NG_STALE_SENDER_US 500000ull

/* Worker heartbeat older than 250 ms -> FAILSAFE. */
#define NG_HB_STALE_NS NG_MS_TO_NS(250u)

/* A proposal older than 100 ms is not used; the gate output is HOLD with
 * NG_R_STALE_PROPOSAL. */
#define NG_PROPOSAL_STALE_NS NG_MS_TO_NS(100u)

/* GPS quality (0..100) below 50, nav confidence below 60 -> DEGRADED. */
#define NG_GPS_DEGRADED_BELOW  50
#define NG_CONF_DEGRADED_BELOW 60

/* Telemetry field limits shared by telemetry_rx validation and safety_rm
 * devctl range checks: quality/confidence are 0..100, flight mode 0..5. */
#define NG_QUALITY_MAX     100
#define NG_FLIGHT_MODE_MAX 5

/* Worker restarts inside the supervisor window that force LOCKOUT. */
#define NG_MAX_RESTARTS 3

/* Startup grace before the first worker heartbeat must arrive (1000 ms). */
#define NG_WORKER_STARTUP_GRACE_MS 1000u

/* Continuous healthy inputs required before any promotion (1000 ms). */
#define NG_RECOVERY_HOLD_NS NG_MS_TO_NS(1000u)

/* Safety loop period; also the loop deadline (10 ms). */
#define NG_LOOP_PERIOD_NS NG_MS_TO_NS(10u)

/* Command gate limits (NORMAL). */
#define NG_LIMIT_NORMAL_MAX_H    10.0f
#define NG_LIMIT_NORMAL_MAX_V    3.0f
#define NG_LIMIT_NORMAL_MAX_YAW  1.5708f
#define NG_LIMIT_NORMAL_MAX_ATT  0.5236f

/* Command gate limits (DEGRADED). */
#define NG_LIMIT_DEGRADED_MAX_H    2.0f
#define NG_LIMIT_DEGRADED_MAX_V    1.0f
#define NG_LIMIT_DEGRADED_MAX_YAW  0.7854f
#define NG_LIMIT_DEGRADED_MAX_ATT  0.2618f

/* Supervisor scheduling priority (SCHED_FIFO): above load 10, below
 * telemetry_rx 30 and the safety loop 50. */
#define NG_SUPERVISOR_PRIO 20

/* Guardian scheduling priority (SCHED_FIFO): just above the supervisor so it
 * can preempt a hung supervisor to kill it. */
#define NG_GUARDIAN_PRIO 22

/* Registered name_attach/name_open service name for the guardian. */
#define NG_GUARDIAN_NAME "navguard_guardian"

/* Default supervisor path used by guardian when -s is not given. */
#define NG_GUARDIAN_DEFAULT_SUP_PATH "/tmp/supervisor"

/* Guardian policy: 200 ms respawn delay, 5 respawns per 60 s, SIGKILL after
 * 500 ms without the supervisor heartbeat pulse, and a 1500 ms startup grace
 * before the first heartbeat must arrive. */
#define NG_GUARDIAN_TICK_MS             50u
#define NG_GUARDIAN_RESPAWN_DELAY_MS    200u
#define NG_GUARDIAN_MAX_RESPAWNS        5u
#define NG_GUARDIAN_HB_STALE_MS         500u
#define NG_GUARDIAN_STARTUP_GRACE_MS    1500u
#define NG_GUARDIAN_RESPAWN_DELAY_NS    NG_MS_TO_NS(NG_GUARDIAN_RESPAWN_DELAY_MS)
#define NG_GUARDIAN_HB_STALE_NS         NG_MS_TO_NS(NG_GUARDIAN_HB_STALE_MS)
#define NG_GUARDIAN_STARTUP_GRACE_NS    NG_MS_TO_NS(NG_GUARDIAN_STARTUP_GRACE_MS)

/* Supervisor -> guardian heartbeat pulse: next free code after
 * NG_PULSE_CHILD_EXIT in ng_ipc.h. */
#define NG_PULSE_GUARDIAN_HB (_PULSE_CODE_MINAVAIL + 3)

/* Default executable path for safety_rm spawned by supervisor. */
#define NG_RM_EXE_PATH "/tmp/safety_rm"


/* Unprivileged worker (estimator) identity; also the group of /dev/navguard/control. */
#define NG_EST_DEFAULT_UID 1000u
#define NG_EST_DEFAULT_GID 1000u
#endif /* NG_CONFIG_H */
