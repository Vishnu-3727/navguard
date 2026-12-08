/*
 * Command gate: state-dependent limit enforcement for nav proposals.
 * Portable C11, no OS calls, no allocation.
 */

#include <math.h>

#include "command_gate.h"
#include "ng_config.h"

const ng_limits_t NG_LIMITS_NORMAL = {
    NG_LIMIT_NORMAL_MAX_H,
    NG_LIMIT_NORMAL_MAX_V,
    NG_LIMIT_NORMAL_MAX_YAW,
    NG_LIMIT_NORMAL_MAX_ATT
};

const ng_limits_t NG_LIMITS_DEGRADED = {
    NG_LIMIT_DEGRADED_MAX_H,
    NG_LIMIT_DEGRADED_MAX_V,
    NG_LIMIT_DEGRADED_MAX_YAW,
    NG_LIMIT_DEGRADED_MAX_ATT
};

static int ng_finite(float v)
{
    return isfinite((double)v) ? 1 : 0;
}

/* Record the first limit hit only: the reason reported is the first one in
 * evaluation order (horizontal speed, vertical speed, yaw, attitude). */
static void ng_note(ng_reason_t *why, ng_reason_t r)
{
    if (why != NULL && *why == NG_R_NONE)
        *why = r;
}

static float ng_clampf(float v, float limit)
{
    if (v > limit)
        return limit;
    if (v < -limit)
        return -limit;
    return v;
}

ng_action_t ng_gate_check(const ng_proposal_t *p, ng_state_t s,
                          ng_proposal_t *out, ng_reason_t *why)
{
    const ng_limits_t *lim;
    double mag;
    int clamped = 0;

    if (why != NULL)
        *why = NG_R_NONE;

    if (p == NULL || out == NULL) {
        if (why != NULL)
            *why = NG_R_NONFINITE;
        return NG_ACT_HOLD;
    }

    /* One bad component rejects the whole proposal. */
    if (!ng_finite(p->vx) || !ng_finite(p->vy) || !ng_finite(p->vz) ||
        !ng_finite(p->yaw_rate) || !ng_finite(p->roll) ||
        !ng_finite(p->pitch)) {
        if (why != NULL)
            *why = NG_R_NONFINITE;
        return NG_ACT_HOLD;
    }

    if (s != NG_ST_NORMAL && s != NG_ST_DEGRADED) {
        if (why != NULL)
            *why = NG_R_STATE;
        return NG_ACT_HOLD;
    }

    lim = (s == NG_ST_NORMAL) ? &NG_LIMITS_NORMAL : &NG_LIMITS_DEGRADED;

    /* Attitude beyond twice the limit is a rejection, never a clamp. */
    if (fabsf(p->roll) > 2.0f * lim->max_att ||
        fabsf(p->pitch) > 2.0f * lim->max_att) {
        if (why != NULL)
            *why = NG_R_ATTITUDE;
        return NG_ACT_HOLD;
    }

    *out = *p;

    /* Scale the horizontal vector to max_h, preserving direction. */
    mag = sqrt((double)p->vx * (double)p->vx +
               (double)p->vy * (double)p->vy);
    if (mag > (double)lim->max_h) {
        double scale = (double)lim->max_h / mag;
        out->vx = (float)((double)p->vx * scale);
        out->vy = (float)((double)p->vy * scale);
        ng_note(why, NG_R_SPEED);
        clamped = 1;
    }

    /* Vertical speed is clamped on its own axis. */
    if (fabsf(out->vz) > lim->max_v) {
        out->vz = copysignf(lim->max_v, out->vz);
        ng_note(why, NG_R_SPEED);
        clamped = 1;
    }

    if (fabsf(out->yaw_rate) > lim->max_yaw) {
        out->yaw_rate = ng_clampf(out->yaw_rate, lim->max_yaw);
        ng_note(why, NG_R_YAW);
        clamped = 1;
    }

    if (fabsf(out->roll) > lim->max_att) {
        out->roll = ng_clampf(out->roll, lim->max_att);
        ng_note(why, NG_R_ATTITUDE);
        clamped = 1;
    }

    if (fabsf(out->pitch) > lim->max_att) {
        out->pitch = ng_clampf(out->pitch, lim->max_att);
        ng_note(why, NG_R_ATTITUDE);
        clamped = 1;
    }

    return clamped ? NG_ACT_CLAMP : NG_ACT_PASS;
}
