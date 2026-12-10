/*
 * Unit tests for qnx/safety_rm/safety_tick.{h,c} and qnx/safety_rm/ng_seqlock.h.
 */

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>

#include "ng_config.h"
#include "ng_seqlock.h"
#include "ng_test.h"
#include "safety_tick.h"

static ng_tick_in_t healthy_in(uint64_t now_ns)
{
    ng_tick_in_t in;
    memset(&in, 0, sizeof in);
    in.has_telem = 1u;
    in.telem_rx_ns = now_ns;
    in.gps_quality = 90u;
    in.nav_confidence = 90u;
    in.estimator_health = 0u;
    in.hb_ns = now_ns;
    in.worker_alive = 1u;
    in.restarts_in_window = 0u;
    in.has_proposal = 1u;
    in.proposal_rx_ns = now_ns;
    in.proposal.vx = 3.0f;
    in.proposal.vy = 0.0f;
    in.proposal.vz = 0.5f;
    in.proposal.yaw_rate = 0.1f;
    in.proposal.roll = 0.05f;
    in.proposal.pitch = -0.05f;
    return in;
}

static void promote_to_normal(ng_sm_t *sm, uint64_t t0_ns)
{
    ng_tick_in_t in = healthy_in(t0_ns);
    ng_decision_t dec;
    ng_transition_t tr;

    ng_sm_init(sm, NG_ACT_HOLD);
    NG_CHECK(ng_safety_tick(sm, &in, t0_ns, 1u, &dec, &tr) == 0);
    NG_CHECK(dec.state == (uint8_t)NG_ST_INIT);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_HOLD);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STATE);

    uint64_t t1 = t0_ns + NG_RECOVERY_HOLD_NS;
    in = healthy_in(t1);
    NG_CHECK(ng_safety_tick(sm, &in, t1, 2u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_NORMAL);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_PASS);
    NG_CHECK(dec.vx == 3.0f);
    NG_CHECK(dec.vz == 0.5f);
    NG_CHECK(dec.loop_seq == 2u);
}

static void test_init_and_normal_pass(void)
{
    ng_sm_t sm;
    promote_to_normal(&sm, NG_MS_TO_NS(100u));
}

static void test_stale_proposal(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(2000u);
    promote_to_normal(&sm, t);

    t += NG_RECOVERY_HOLD_NS + NG_MS_TO_NS(200u);
    ng_tick_in_t in = healthy_in(t);
    in.proposal_rx_ns = t - NG_MS_TO_NS(101u);

    ng_decision_t dec;
    ng_transition_t tr;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 0);
    NG_CHECK(dec.state == (uint8_t)NG_ST_NORMAL);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_HOLD);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STALE_PROPOSAL);
    NG_CHECK(dec.vx == 0.0f && dec.vy == 0.0f && dec.vz == 0.0f && dec.yaw_rate == 0.0f);
}

static void test_stale_telem_failsafe(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    ng_sm_init(&sm, NG_ACT_RTL);

    ng_tick_in_t in = healthy_in(t);
    in.telem_rx_ns = t;
    ng_decision_t dec;
    ng_transition_t tr;

    /* Promote to NORMAL first. */
    ng_safety_tick(&sm, &in, t, 1u, &dec, &tr);
    t += NG_RECOVERY_HOLD_NS;
    in = healthy_in(t);
    ng_safety_tick(&sm, &in, t, 2u, &dec, &tr);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    /* Now telemetry is 501 ms old -> FAILSAFE with fallback RTL and zero vel. */
    t += NG_MS_TO_NS(501u);
    in.hb_ns = t;
    in.proposal_rx_ns = t;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_FAILSAFE);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_RTL);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STATE);
    NG_CHECK(dec.vx == 0.0f && dec.vy == 0.0f && dec.vz == 0.0f && dec.yaw_rate == 0.0f);
}

/* A4 gap audit finding 3: HB stale-after-receipt -> FAILSAFE at decision-output. */
static void test_hb_stale_to_failsafe(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    ng_sm_init(&sm, NG_ACT_RTL);

    ng_tick_in_t in = healthy_in(t);
    ng_decision_t dec;
    ng_transition_t tr;

    ng_safety_tick(&sm, &in, t, 1u, &dec, &tr);
    t += NG_RECOVERY_HOLD_NS;
    in = healthy_in(t);
    ng_safety_tick(&sm, &in, t, 2u, &dec, &tr);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    t += NG_MS_TO_NS(100u);
    in = healthy_in(t);
    in.hb_ns = t - NG_HB_STALE_NS - 1u; /* stale-after-receipt */
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_HB_STALE);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_RTL);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STATE);
    NG_CHECK(dec.vx == 0.0f && dec.vy == 0.0f && dec.vz == 0.0f &&
             dec.yaw_rate == 0.0f);
}

static void test_est_failed_to_failsafe(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    ng_sm_init(&sm, NG_ACT_RTL);

    ng_tick_in_t in = healthy_in(t);
    ng_decision_t dec;
    ng_transition_t tr;

    ng_safety_tick(&sm, &in, t, 1u, &dec, &tr);
    t += NG_RECOVERY_HOLD_NS;
    in = healthy_in(t);
    ng_safety_tick(&sm, &in, t, 2u, &dec, &tr);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    t += NG_MS_TO_NS(10u);
    in = healthy_in(t);
    in.estimator_health = 2u; /* FAILED */
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_EST_FAILED);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_RTL);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STATE);
    NG_CHECK(dec.vx == 0.0f && dec.vy == 0.0f && dec.vz == 0.0f &&
             dec.yaw_rate == 0.0f);
}

static void test_worker_crash_to_failsafe(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    ng_sm_init(&sm, NG_ACT_RTL);

    ng_tick_in_t in = healthy_in(t);
    ng_decision_t dec;
    ng_transition_t tr;

    ng_safety_tick(&sm, &in, t, 1u, &dec, &tr);
    t += NG_RECOVERY_HOLD_NS;
    in = healthy_in(t);
    ng_safety_tick(&sm, &in, t, 2u, &dec, &tr);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    t += NG_MS_TO_NS(10u);
    in = healthy_in(t);
    in.worker_alive = 0u;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_WORKER_CRASH);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_RTL);
    NG_CHECK(dec.reason == (uint16_t)NG_R_STATE);
    NG_CHECK(dec.vx == 0.0f && dec.vy == 0.0f && dec.vz == 0.0f &&
             dec.yaw_rate == 0.0f);
}

static void test_nan_and_clamp(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    promote_to_normal(&sm, t);
    t += NG_RECOVERY_HOLD_NS;

    ng_tick_in_t in = healthy_in(t);
    in.proposal.vx = NAN;
    ng_decision_t dec;
    ng_transition_t tr;

    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 0);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_HOLD);
    NG_CHECK(dec.reason == (uint16_t)NG_R_NONFINITE);
    NG_CHECK(dec.vx == 0.0f);

    /* Over-speed proposal clamps in NORMAL to 10 m/s. */
    in = healthy_in(t);
    in.proposal.vx = 25.0f;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 4u, &dec, &tr) == 0);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_CLAMP);
    NG_CHECK(fabsf(dec.vx - NG_LIMIT_NORMAL_MAX_H) < 1e-4f);
}

static void test_degraded_and_lockout_and_no_telem(void)
{
    ng_sm_t sm;
    uint64_t t = NG_MS_TO_NS(100u);
    promote_to_normal(&sm, t);
    t += NG_RECOVERY_HOLD_NS;

    /* Low GPS -> DEGRADED, horizontal clamped to 2.0 m/s. */
    ng_tick_in_t in = healthy_in(t);
    in.gps_quality = 30u;
    in.proposal.vx = 5.0f;
    ng_decision_t dec;
    ng_transition_t tr;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 3u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_DEGRADED);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_CLAMP);
    NG_CHECK(fabsf(dec.vx - NG_LIMIT_DEGRADED_MAX_H) < 1e-4f);

    /* 3 restarts -> LOCKOUT, holds with NG_R_LOCKOUT. */
    t += NG_MS_TO_NS(10u);
    in = healthy_in(t);
    in.restarts_in_window = 3u;
    NG_CHECK(ng_safety_tick(&sm, &in, t, 4u, &dec, &tr) == 1);
    NG_CHECK(dec.state == (uint8_t)NG_ST_LOCKOUT);
    NG_CHECK(dec.action == (uint8_t)NG_ACT_HOLD);
    NG_CHECK(dec.reason == (uint16_t)NG_R_LOCKOUT);
    NG_CHECK(dec.vx == 0.0f);

    /* Never-received telemetry must never reach NORMAL. */
    ng_sm_t sm2;
    ng_sm_init(&sm2, NG_ACT_HOLD);
    t = NG_MS_TO_NS(2000u);
    in = healthy_in(t);
    in.has_telem = 0u;
    ng_safety_tick(&sm2, &in, t, 1u, &dec, &tr);
    NG_CHECK(dec.state != (uint8_t)NG_ST_NORMAL);
    NG_CHECK(dec.state == (uint8_t)NG_ST_FAILSAFE);
}

static void test_timing_record(void)
{
    ng_timing_t tm;
    ng_timing_init(&tm);

    /* First tick: period 0 ignored in min/max; lateness+exec == 10 ms -> not a miss. */
    ng_timing_record(&tm, 0u, NG_MS_TO_NS(4u), NG_MS_TO_NS(6u));
    NG_CHECK(tm.ticks == 1u);
    NG_CHECK(tm.window_ticks == 1u);
    NG_CHECK(tm.misses == 0u);
    NG_CHECK(tm.min_period_ns == 0u);
    NG_CHECK(tm.max_period_ns == 0u);

    /* Second tick: lateness+exec > 10 ms -> miss; period counted in min/max. */
    ng_timing_record(&tm, NG_MS_TO_NS(10u), NG_MS_TO_NS(5u), NG_MS_TO_NS(5u) + 1u);
    NG_CHECK(tm.ticks == 2u);
    NG_CHECK(tm.window_ticks == 2u);
    NG_CHECK(tm.misses == 1u);
    NG_CHECK(tm.min_period_ns == NG_MS_TO_NS(10u));
    NG_CHECK(tm.max_period_ns == NG_MS_TO_NS(10u));

    /* Re-initialising clears all counters and min/max fields. */
    ng_timing_init(&tm);
    NG_CHECK(tm.ticks == 0u);
    NG_CHECK(tm.window_ticks == 0u);
    NG_CHECK(tm.misses == 0u);
    NG_CHECK(tm.min_period_ns == 0u);
    NG_CHECK(tm.max_period_ns == 0u);
    NG_CHECK(tm.max_lateness_ns == 0u);
    NG_CHECK(tm.max_exec_ns == 0u);
    NG_CHECK(tm.ring_head == 0u);
    for (size_t i = 0u; i < 6u; i++)
        NG_CHECK(tm.late_hist[i] == 0u);
}

static void test_timing_late_hist(void)
{
    ng_timing_t tm;
    ng_timing_init(&tm);

    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 99ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 100ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 249ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 250ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 499ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 500ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 749ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 750ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 999ull * 1000ull, 100000ull);
    ng_timing_record(&tm, NG_LOOP_PERIOD_NS, 1000ull * 1000ull, 100000ull);

    NG_CHECK(tm.late_hist[0] == 1u);
    NG_CHECK(tm.late_hist[1] == 2u);
    NG_CHECK(tm.late_hist[2] == 2u);
    NG_CHECK(tm.late_hist[3] == 2u);
    NG_CHECK(tm.late_hist[4] == 2u);
    NG_CHECK(tm.late_hist[5] == 1u);

    ng_timing_init(&tm);
    for (size_t i = 0u; i < 6u; i++)
        NG_CHECK(tm.late_hist[i] == 0u);
}

static void test_seqlock(void)
{
    struct {
        ng_seqlock_t lock;
        uint32_t     val;
    } slot;
    uint32_t out = 0u;

    ng_seq_init(&slot.lock);
    ng_seq_write_begin(&slot.lock);
    slot.val = 42u;
    ng_seq_write_end(&slot.lock);

    NG_CHECK(ng_seq_read(&slot.lock, &out, &slot.val, sizeof out) == 1);
    NG_CHECK(out == 42u);

    /* Simulate a writer in progress by leaving seq odd. */
    atomic_store(&slot.lock.seq, 3u);
    NG_CHECK(ng_seq_read(&slot.lock, &out, &slot.val, sizeof out) == 0);
}

static void test_no_hb_stays_out_of_normal(void)
{
    ng_sm_t sm;
    ng_sm_init(&sm, NG_ACT_HOLD);
    ng_decision_t dec;
    ng_transition_t tr;

    uint64_t t0 = NG_MS_TO_NS(100u);
    for (uint64_t dt = 0u; dt <= NG_MS_TO_NS(2000u); dt += NG_LOOP_PERIOD_NS) {
        uint64_t t = t0 + dt;
        ng_tick_in_t in = healthy_in(t);
        in.hb_ns = 0u;
        ng_safety_tick(&sm, &in, t, (uint32_t)(dt / NG_LOOP_PERIOD_NS) + 1u,
                       &dec, &tr);
        NG_CHECK(dec.state != (uint8_t)NG_ST_NORMAL);
    }
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
}

int main(void)
{
    test_init_and_normal_pass();
    test_stale_proposal();
    test_stale_telem_failsafe();
    test_hb_stale_to_failsafe();
    test_est_failed_to_failsafe();
    test_worker_crash_to_failsafe();
    test_nan_and_clamp();
    test_degraded_and_lockout_and_no_telem();
    test_timing_record();
    test_timing_late_hist();
    test_seqlock();
    test_no_hb_stays_out_of_normal();
    return ng_test_summary("test_safety_tick");
}
