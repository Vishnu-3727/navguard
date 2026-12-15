/*
 * Portable safety-loop tick and timing recorder. No OS calls, no allocation.
 */

#include "safety_tick.h"

#include <string.h>

#include "command_gate.h"
#include "ng_config.h"

static uint64_t age_ns(uint64_t now_ns, uint64_t rx_ns)
{
    return (now_ns >= rx_ns) ? (now_ns - rx_ns) : 0u;
}

static void zero_decision_vel(ng_decision_t *out)
{
    out->vx = 0.0f;
    out->vy = 0.0f;
    out->vz = 0.0f;
    out->yaw_rate = 0.0f;
}

int ng_safety_tick(ng_sm_t *sm, const ng_tick_in_t *in, uint64_t now_ns,
                   uint32_t loop_seq, ng_decision_t *out, ng_transition_t *tr)
{
    ng_health_t h;
    int changed;
    ng_action_t act = NG_ACT_HOLD;
    ng_reason_t reason = NG_R_STATE;
    ng_proposal_t gated;

    if (sm == NULL || in == NULL || out == NULL)
        return 0;

    h.telem_age_ns = in->has_telem ? age_ns(now_ns, in->telem_rx_ns) : UINT64_MAX;
    /* Require at least one worker heartbeat before hb_age_ns is considered fresh. */
    h.hb_age_ns = (in->hb_ns == 0u) ? UINT64_MAX : age_ns(now_ns, in->hb_ns);
    h.gps_quality = in->gps_quality;
    h.nav_confidence = in->nav_confidence;
    h.estimator_health = in->estimator_health;
    h.worker_alive = in->worker_alive;
    h.restarts_in_window = in->restarts_in_window;
    h.fence_dist_m = in->fence_dist_m;
    h.alt_m = in->alt_m;

    changed = ng_sm_step(sm, &h, now_ns, tr);

    zero_decision_vel(out);

    switch (sm->state) {
    case NG_ST_INIT:
        act = NG_ACT_HOLD;
        reason = NG_R_STATE;
        break;
    case NG_ST_FAILSAFE:
        act = sm->fallback;
        reason = NG_R_STATE;
        break;
    case NG_ST_LOCKOUT:
        act = NG_ACT_HOLD;
        reason = NG_R_LOCKOUT;
        break;
    case NG_ST_NORMAL:
    case NG_ST_DEGRADED:
        if (!in->has_proposal ||
            age_ns(now_ns, in->proposal_rx_ns) > NG_PROPOSAL_STALE_NS) {
            act = NG_ACT_HOLD;
            reason = NG_R_STALE_PROPOSAL;
        } else {
            act = ng_gate_check(&in->proposal, sm->state, &gated, &reason);
            if (act == NG_ACT_PASS || act == NG_ACT_CLAMP) {
                out->vx = gated.vx;
                out->vy = gated.vy;
                out->vz = gated.vz;
                out->yaw_rate = gated.yaw_rate;
            }
        }
        break;
    default:
        act = NG_ACT_HOLD;
        reason = NG_R_STATE;
        break;
    }

    out->state = (uint8_t)sm->state;
    out->action = (uint8_t)act;
    out->reason = (uint16_t)reason;
    out->loop_seq = loop_seq;

    return changed;
}

void ng_timing_init(ng_timing_t *t)
{
    if (t == NULL)
        return;
    memset(t, 0, sizeof *t);
}

void ng_timing_record(ng_timing_t *t, uint64_t period_ns,
                      uint64_t lateness_ns, uint64_t exec_ns)
{
    if (t == NULL)
        return;

    t->ticks++;
    t->window_ticks++;
    if (lateness_ns > NG_LOOP_PERIOD_NS ||
        exec_ns > NG_LOOP_PERIOD_NS - lateness_ns) {
        t->misses++;
    }

    t->last_exec_ns = exec_ns;
    if (exec_ns > t->max_exec_ns)
        t->max_exec_ns = exec_ns;

    t->last_period_ns = period_ns;
    if (period_ns > 0u) {
        if (t->min_period_ns == 0u || period_ns < t->min_period_ns)
            t->min_period_ns = period_ns;
        if (period_ns > t->max_period_ns)
            t->max_period_ns = period_ns;
    }

    if (lateness_ns > t->max_lateness_ns)
        t->max_lateness_ns = lateness_ns;

    uint64_t late_us = lateness_ns / 1000ull;
    size_t bucket;
    if (late_us < 100ull)
        bucket = 0u;
    else if (late_us < 250ull)
        bucket = 1u;
    else if (late_us < 500ull)
        bucket = 2u;
    else if (late_us < 750ull)
        bucket = 3u;
    else if (late_us < 1000ull)
        bucket = 4u;
    else
        bucket = 5u;
    t->late_hist[bucket]++;

    t->ring[t->ring_head] =
        (exec_ns > (uint64_t)UINT32_MAX) ? UINT32_MAX : (uint32_t)exec_ns;
    t->ring_head = (t->ring_head + 1u) % NG_TIMING_RING_LEN;
}
