#ifndef NG_SAFETY_TYPES_H
#define NG_SAFETY_TYPES_H

/*
 * Shared safety vocabulary: states, actions, reasons and the per-state
 * command limits. Header-only so the resource manager, the state machine,
 * the command gate and the host tests all agree on the same values.
 */

typedef enum {
    NG_ST_INIT = 0,
    NG_ST_NORMAL,
    NG_ST_DEGRADED,
    NG_ST_FAILSAFE,
    NG_ST_LOCKOUT
} ng_state_t;

typedef enum {
    NG_ACT_PASS = 0,
    NG_ACT_CLAMP,
    NG_ACT_HOLD,
    NG_ACT_LAND,
    NG_ACT_RTL,
    NG_ACT_DISARM
} ng_action_t;

typedef enum {
    NG_R_NONE = 0,
    NG_R_NONFINITE,
    NG_R_STATE,
    NG_R_STALE_PROPOSAL,
    NG_R_SPEED,
    NG_R_ATTITUDE,
    NG_R_YAW,
    NG_R_TELEM_STALE,
    NG_R_HB_STALE,
    NG_R_GPS,
    NG_R_CONF,
    NG_R_EST_FAILED,
    NG_R_WORKER_CRASH,
    NG_R_LOCKOUT,
    NG_R_OPERATOR,
    NG_R_GEOFENCE
} ng_reason_t;

/* Command limits for one safety state: horizontal speed, vertical speed,
 * yaw rate and roll/pitch attitude (all magnitudes, SI units). */
typedef struct {
    float max_h;
    float max_v;
    float max_yaw;
    float max_att;
} ng_limits_t;

#endif /* NG_SAFETY_TYPES_H */
