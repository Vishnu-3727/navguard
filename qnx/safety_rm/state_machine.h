#ifndef NG_STATE_MACHINE_H
#define NG_STATE_MACHINE_H

/*
 * Safety state machine: the authority on which state the vehicle is in.
 *
 * Inputs are already-validated health facts (ages in nanoseconds, quality
 * scores, worker liveness); all thresholds live in ng_config.h. Portable C11,
 * no OS calls, no allocation.
 *
 *   INIT     -> NORMAL    after 1000 ms fully healthy
 *   any      -> FAILSAFE  telem stale, heartbeat stale, estimator FAILED,
 *                         or worker not alive
 *   NORMAL   -> DEGRADED  gps_quality < 50 or nav_confidence < 60
 *   DEGRADED -> NORMAL    after 1000 ms fully healthy
 *   FAILSAFE -> DEGRADED  after 1000 ms healthy enough (fresh, alive, est ok);
 *                         FAILSAFE never goes straight to NORMAL
 *   any      -> LOCKOUT   3 worker restarts inside the supervisor window
 *   LOCKOUT  -> FAILSAFE  only via ng_sm_operator_reset, and only when the
 *                         health inputs are fresh
 */

#include <stdint.h>

#include "ng_safety_types.h"

#define NG_ESTIMATOR_OK       0
#define NG_ESTIMATOR_DEGRADED 1
#define NG_ESTIMATOR_FAILED   2

typedef struct {
    uint64_t telem_age_ns;      /* age of the newest telemetry sample */
    uint64_t hb_age_ns;         /* age of the newest worker heartbeat */
    uint8_t  gps_quality;       /* 0..100 */
    uint8_t  nav_confidence;    /* 0..100 */
    uint8_t  estimator_health;  /* 0 OK, 1 DEGRADED, 2 FAILED */
    uint8_t  worker_alive;      /* 0 = process gone */
    uint8_t  restarts_in_window;
    float    fence_dist_m;      /* horizontal distance from home origin (0,0) */
    float    alt_m;             /* altitude above home (m) */
} ng_health_t;

typedef struct {
    ng_state_t  from;
    ng_state_t  to;
    ng_reason_t reason;
    uint64_t    t_ns;
} ng_transition_t;

typedef struct {
    ng_state_t   state;
    uint64_t     healthy_since_ns;
    int          healthy;
    ng_action_t  fallback;      /* action the vehicle executes in FAILSAFE */
    uint8_t      geofence_breach; /* latched: FAILSAFE exit needs margin reentry */
} ng_sm_t;

/* Start in INIT with the given fallback action. */
void ng_sm_init(ng_sm_t *sm, ng_action_t fallback);

/*
 * Advance the machine by one safety-loop period.
 * Returns 1 and fills *tr when the state changed, 0 otherwise. On a
 * transition *tr describes from/to/reason/t_ns; tr may be NULL.
 */
int ng_sm_step(ng_sm_t *sm, const ng_health_t *h, uint64_t now_ns,
               ng_transition_t *tr);

/*
 * Operator-requested reset out of LOCKOUT.
 * Returns 1 (and fills *tr) only when the machine is in LOCKOUT, the restart
 * count is below NG_MAX_RESTARTS, and the health inputs are fresh; the machine
 * then goes to FAILSAFE, never straight to NORMAL. Returns 0 and changes
 * nothing otherwise.
 */
int ng_sm_operator_reset(ng_sm_t *sm, const ng_health_t *h, uint64_t now_ns,
                         ng_transition_t *tr);

#endif /* NG_STATE_MACHINE_H */
