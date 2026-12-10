/*
 * Unit tests for the NavGuard command gate (qnx/safety_rm/command_gate.*).
 * State-dependent limits, clamping vs rejection, and non-finite handling.
 */

#include <math.h>
#include <string.h>

#include "ng_protocol.h"
#include "ng_safety_types.h"
#include "ng_test.h"
#include "command_gate.h"

static void proposal_zero(ng_proposal_t *p)
{
    memset(p, 0, sizeof *p);
}

static void test_pass_unchanged(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vx = 5.0f;
    p.vy = -3.0f;
    p.vz = 1.0f;
    p.yaw_rate = 0.5f;
    p.roll = 0.1f;
    p.pitch = -0.2f;

    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_PASS);
    NG_CHECK(why == NG_R_NONE);
    NG_CHECK(out.vx == p.vx);
    NG_CHECK(out.vy == p.vy);
    NG_CHECK(out.vz == p.vz);
    NG_CHECK(out.yaw_rate == p.yaw_rate);
    NG_CHECK(out.roll == p.roll);
    NG_CHECK(out.pitch == p.pitch);
}

static void test_clamp_horizontal_normal(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vx = 20.0f;

    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(why == NG_R_SPEED);
    NG_CHECK(out.vx == 10.0f);
    NG_CHECK(out.vy == 0.0f);
}

/* Review Focus 4: just over the limit is clamped, not rejected. */
static void test_just_over_limit_clamped(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vx = 10.0001f;

    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(why == NG_R_SPEED);
    NG_CHECK(out.vx == 10.0f);
}

/* A4 gap audit finding 7: exactly-at-limit horizontal magnitude passes. */
static void test_horizontal_at_limit_passes(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vx = 10.0f; /* exactly NG_LIMIT_NORMAL_MAX_H */

    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_PASS);
    NG_CHECK(why == NG_R_NONE);
    NG_CHECK(out.vx == 10.0f);
}

static void test_clamp_degraded_preserves_direction(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;
    double mag;

    proposal_zero(&p);
    p.vx = 6.0f;
    p.vy = 8.0f;

    NG_CHECK(ng_gate_check(&p, NG_ST_DEGRADED, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(why == NG_R_SPEED);

    mag = sqrt((double)out.vx * (double)out.vx +
               (double)out.vy * (double)out.vy);
    NG_CHECK(fabs(mag - 2.0) <= 1e-5);
    /* Direction preserved: 6:8 scales by 0.2. */
    NG_CHECK(fabs((double)out.vx - 1.2) <= 1e-5);
    NG_CHECK(fabs((double)out.vy - 1.6) <= 1e-5);
}

static void test_clamp_vertical_yaw_attitude(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vz = -4.5f;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(out.vz == -3.0f);

    proposal_zero(&p);
    p.yaw_rate = 2.0f;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(why == NG_R_YAW);
    NG_CHECK(out.yaw_rate == 1.5708f);

    proposal_zero(&p);
    p.roll = 0.9f;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_CLAMP);
    NG_CHECK(why == NG_R_ATTITUDE);
    NG_CHECK(out.roll == 0.5236f);
}

/* Review Focus 4: any NaN/Inf component rejects the whole proposal. */
static void test_nonfinite_rejected(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vz = NAN;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_NONFINITE);

    proposal_zero(&p);
    p.yaw_rate = INFINITY;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_NONFINITE);

    proposal_zero(&p);
    p.roll = -INFINITY;
    NG_CHECK(ng_gate_check(&p, NG_ST_DEGRADED, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_NONFINITE);
}

static void test_inactive_states_hold(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.vx = 1.0f;

    NG_CHECK(ng_gate_check(&p, NG_ST_INIT, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_STATE);

    NG_CHECK(ng_gate_check(&p, NG_ST_FAILSAFE, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_STATE);

    NG_CHECK(ng_gate_check(&p, NG_ST_LOCKOUT, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_STATE);
}

/* Attitude beyond twice the limit is a reject, never a clamp. */
static void test_excessive_attitude_rejected(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;

    proposal_zero(&p);
    p.roll = 1.2f;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_ATTITUDE);

    proposal_zero(&p);
    p.pitch = -0.6f; /* over 2 * 0.2618 in DEGRADED */
    NG_CHECK(ng_gate_check(&p, NG_ST_DEGRADED, &out, &why) == NG_ACT_HOLD);
    NG_CHECK(why == NG_R_ATTITUDE);
}

/* Review Focus 4: negative zero and subnormal values pass untouched. */
static void test_negative_zero_and_subnormal(void)
{
    ng_proposal_t p;
    ng_proposal_t out;
    ng_reason_t why = NG_R_NONE;
    float tiny = 1e-40f;

    proposal_zero(&p);
    p.vx = -0.0f;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_PASS);
    NG_CHECK(why == NG_R_NONE);
    NG_CHECK(signbit(out.vx) != 0);

    proposal_zero(&p);
    p.vx = tiny;
    p.vy = -tiny;
    NG_CHECK(ng_gate_check(&p, NG_ST_NORMAL, &out, &why) == NG_ACT_PASS);
    NG_CHECK(out.vx == tiny);
    NG_CHECK(out.vy == -tiny);
}

int main(void)
{
    test_pass_unchanged();
    test_clamp_horizontal_normal();
    test_just_over_limit_clamped();
    test_horizontal_at_limit_passes();
    test_clamp_degraded_preserves_direction();
    test_clamp_vertical_yaw_attitude();
    test_nonfinite_rejected();
    test_inactive_states_hold();
    test_excessive_attitude_rejected();
    test_negative_zero_and_subnormal();
    return ng_test_summary("test_gate");
}
