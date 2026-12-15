/*
 * Safety state machine. Portable C11, no OS calls, no allocation.
 */

#include <math.h>
#include <stddef.h>

#include "state_machine.h"

#include "ng_config.h"

static int ng_est_ok(uint8_t estimator_health)
{
    return (estimator_health == NG_ESTIMATOR_OK ||
            estimator_health == NG_ESTIMATOR_DEGRADED) ? 1 : 0;
}

static int ng_fence_inside(const ng_health_t *h, float margin)
{
    /* Non-finite counts as outside (breach). */
    if (!isfinite(h->fence_dist_m) || !isfinite(h->alt_m))
        return 0;
    if (h->fence_dist_m > (NG_FENCE_RADIUS_M - margin))
        return 0;
    if (h->alt_m > (NG_FENCE_ALT_MAX_M - margin))
        return 0;
    return 1;
}

void ng_sm_init(ng_sm_t *sm, ng_action_t fallback)
{
    if (sm == NULL)
        return;
    sm->state = NG_ST_INIT;
    sm->healthy_since_ns = 0;
    sm->healthy = 0;
    sm->fallback = fallback;
    sm->geofence_breach = 0u;
}

/* Change state, resetting the recovery hold. A "transition" to the state the
 * machine is already in is not a transition: it only restarts the hold. */
static int ng_enter(ng_sm_t *sm, ng_state_t to, ng_reason_t reason,
                    uint64_t now_ns, ng_transition_t *tr)
{
    sm->healthy = 0;

    if (sm->state == to)
        return 0;

    if (tr != NULL) {
        tr->from = sm->state;
        tr->to = to;
        tr->reason = reason;
        tr->t_ns = now_ns;
    }
    sm->state = to;
    return 1;
}

/*
 * Recovery hold: 1 once the inputs have been continuously acceptable for
 * NG_RECOVERY_HOLD_NS, with the run timed from its first healthy sample.
 * Any unhealthy sample restarts the run.
 */
static int ng_hold_ok(ng_sm_t *sm, int healthy_now, uint64_t now_ns)
{
    if (!healthy_now) {
        sm->healthy = 0;
        return 0;
    }

    if (!sm->healthy || now_ns < sm->healthy_since_ns) {
        sm->healthy = 1;
        sm->healthy_since_ns = now_ns;
        return 0;
    }

    return (now_ns - sm->healthy_since_ns) >= NG_RECOVERY_HOLD_NS ? 1 : 0;
}

int ng_sm_step(ng_sm_t *sm, const ng_health_t *h, uint64_t now_ns,
               ng_transition_t *tr)
{
    int telem_fresh;
    int hb_fresh;
    int est_ok;
    int alive;
    int fully_healthy;
    int fence_bad;
    int fence_inside_margin;

    if (sm == NULL || h == NULL)
        return 0;

    /* LOCKOUT is terminal until an operator reset. */
    if (sm->state == NG_ST_LOCKOUT)
        return 0;

    if (h->restarts_in_window >= NG_MAX_RESTARTS)
        return ng_enter(sm, NG_ST_LOCKOUT, NG_R_LOCKOUT, now_ns, tr);

    telem_fresh = (h->telem_age_ns <= NG_TELEM_STALE_NS);
    hb_fresh = (h->hb_age_ns <= NG_HB_STALE_NS);
    est_ok = ng_est_ok(h->estimator_health);
    alive = (h->worker_alive != 0u);

    if (!telem_fresh)
        return ng_enter(sm, NG_ST_FAILSAFE, NG_R_TELEM_STALE, now_ns, tr);
    if (!hb_fresh)
        return ng_enter(sm, NG_ST_FAILSAFE, NG_R_HB_STALE, now_ns, tr);
    if (!est_ok)
        return ng_enter(sm, NG_ST_FAILSAFE, NG_R_EST_FAILED, now_ns, tr);
    if (!alive)
        return ng_enter(sm, NG_ST_FAILSAFE, NG_R_WORKER_CRASH, now_ns, tr);

    fence_bad = !ng_fence_inside(h, 0.0f);
    fence_inside_margin = ng_fence_inside(h, NG_FENCE_REENTRY_MARGIN_M);
    if (fence_bad) {
        sm->geofence_breach = 1;
        return ng_enter(sm, NG_ST_FAILSAFE, NG_R_GEOFENCE, now_ns, tr);
    }

    fully_healthy = (h->gps_quality >= NG_GPS_DEGRADED_BELOW &&
                     h->nav_confidence >= NG_CONF_DEGRADED_BELOW);

    switch (sm->state) {
    case NG_ST_INIT:
        if (ng_hold_ok(sm, fully_healthy, now_ns))
            return ng_enter(sm, NG_ST_NORMAL, NG_R_NONE, now_ns, tr);
        return 0;

    case NG_ST_NORMAL:
        if (!fully_healthy) {
            ng_reason_t why = (h->gps_quality < NG_GPS_DEGRADED_BELOW)
                                  ? NG_R_GPS
                                  : NG_R_CONF;
            return ng_enter(sm, NG_ST_DEGRADED, why, now_ns, tr);
        }
        /* Nothing to time while healthy in NORMAL. */
        sm->healthy = 0;
        return 0;

    case NG_ST_DEGRADED:
        if (ng_hold_ok(sm, fully_healthy, now_ns))
            return ng_enter(sm, NG_ST_NORMAL, NG_R_NONE, now_ns, tr);
        return 0;

    case NG_ST_FAILSAFE: {
        /* Fresh, alive and estimator sane is enough to leave FAILSAFE, and
         * only as far as DEGRADED. A geofence breach that latched this
         * FAILSAFE additionally requires being back inside by the margin. */
        int ok = sm->geofence_breach ? fence_inside_margin : 1;
        if (ng_hold_ok(sm, ok, now_ns)) {
            sm->geofence_breach = 0;
            return ng_enter(sm, NG_ST_DEGRADED, NG_R_NONE, now_ns, tr);
        }
        return 0;
    }

    case NG_ST_LOCKOUT:
    default:
        return 0;
    }
}

int ng_sm_operator_reset(ng_sm_t *sm, const ng_health_t *h, uint64_t now_ns,
                         ng_transition_t *tr)
{
    if (sm == NULL || h == NULL)
        return 0;
    if (sm->state != NG_ST_LOCKOUT)
        return 0;
    if (h->restarts_in_window >= NG_MAX_RESTARTS)
        return 0;

    if (h->telem_age_ns > NG_TELEM_STALE_NS)
        return 0;
    if (h->hb_age_ns > NG_HB_STALE_NS)
        return 0;
    if (!ng_est_ok(h->estimator_health))
        return 0;
    if (h->worker_alive == 0u)
        return 0;

    sm->geofence_breach = 0u;
    return ng_enter(sm, NG_ST_FAILSAFE, NG_R_OPERATOR, now_ns, tr);
}
