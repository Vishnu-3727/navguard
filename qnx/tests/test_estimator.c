#include <math.h>
#include <stdint.h>
#include <string.h>

#include "nav_estimator.h"
#include "ng_config.h"
#include "ng_test.h"

static ng_telemetry_t make_telem(float pos_n, float pos_e, float pos_d,
                                 uint8_t gps, uint8_t conf)
{
    ng_telemetry_t t;
    memset(&t, 0, sizeof t);
    t.pos_n = pos_n;
    t.pos_e = pos_e;
    t.pos_d = pos_d;
    t.alt_m = -pos_d;
    t.gps_quality = gps;
    t.nav_confidence = conf;
    t.estimator_health = 0u;
    t.flight_mode = 2u;
    return t;
}

/* Compute expected horizontal velocity with 0.5/s P-gain and 3.0 m/s cap. */
static void expected_horiz_vel(float pos_n, float pos_e,
                               float wp_n, float wp_e,
                               float *exp_vx, float *exp_vy)
{
    float raw_vx = 0.5f * (wp_n - pos_n);
    float raw_vy = 0.5f * (wp_e - pos_e);
    float raw_spd = hypotf(raw_vx, raw_vy);
    float scale = (raw_spd > 3.0f) ? (3.0f / raw_spd) : 1.0f;
    *exp_vx = raw_vx * scale;
    *exp_vy = raw_vy * scale;
}

int main(void)
{
    ng_nav_t nav;
    ng_proposal_t prop;
    uint8_t conf = 0u;
    int faulted = 0;

    /* 1. Heads toward the first waypoint (0,0) when far away, speed capped at 3.0 m/s. */
    ng_nav_init(&nav);
    ng_telemetry_t t = make_telem(-10.0f, -10.0f, -10.0f, 90u, 85u);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(conf == 85u);
    NG_CHECK(prop.vx > 0.0f && prop.vy > 0.0f);
    NG_CHECK(fabsf(prop.vx - prop.vy) < 1e-5f);
    NG_CHECK(fabsf(hypotf(prop.vx, prop.vy) - 3.0f) < 1e-5f);
    NG_CHECK(fabsf(prop.vz) < 1e-5f);
    NG_CHECK(prop.yaw_rate == 0.0f && prop.roll == 0.0f && prop.pitch == 0.0f);

    /* Proportional gain 0.5/s when below the 3.0 m/s cap. */
    ng_nav_init(&nav);
    t = make_telem(-4.0f, 0.0f, -10.0f, 95u, 95u);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(fabsf(prop.vx - 2.0f) < 1e-5f);
    NG_CHECK(fabsf(prop.vy) < 1e-5f);

    /* 2. Advances waypoint when within 1.0 m horizontally around the 20 m square. */
    /* At (0,0) -> advances from wp0 (0,0) to wp1 (20,0): heads north. */
    ng_nav_init(&nav);
    t = make_telem(0.5f, 0.0f, -10.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(nav.wp_idx == 1u);
    NG_CHECK(prop.vx > 0.0f && fabsf(prop.vy) < 1e-5f);

    /* Within 1.0 m of (20,0) -> advances to wp2 (20,20): heads east. */
    float exp_vx = 0.0f;
    float exp_vy = 0.0f;
    t = make_telem(19.5f, 0.0f, -10.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1020000000ull, &prop, &conf);
    NG_CHECK(nav.wp_idx == 2u);
    expected_horiz_vel(19.5f, 0.0f, 20.0f, 20.0f, &exp_vx, &exp_vy);
    NG_CHECK(prop.vy > 0.0f && fabsf(prop.vx - exp_vx) < 1e-5f && fabsf(prop.vy - exp_vy) < 1e-5f);
    NG_CHECK(fabsf(hypotf(prop.vx, prop.vy) - 3.0f) < 1e-4f);

    /* Within 1.0 m of (20,20) -> advances to wp3 (0,20): heads south. */
    t = make_telem(20.0f, 19.2f, -10.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1040000000ull, &prop, &conf);
    NG_CHECK(nav.wp_idx == 3u);
    expected_horiz_vel(20.0f, 19.2f, 0.0f, 20.0f, &exp_vx, &exp_vy);
    NG_CHECK(prop.vx < 0.0f && fabsf(prop.vy - exp_vy) < 1e-5f && fabsf(prop.vx - exp_vx) < 1e-5f);
    NG_CHECK(fabsf(hypotf(prop.vx, prop.vy) - 3.0f) < 1e-4f);

    /* Within 1.0 m of (0,20) -> advances back to wp0 (0,0): heads west. */
    t = make_telem(0.3f, 20.0f, -10.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1060000000ull, &prop, &conf);
    NG_CHECK(nav.wp_idx == 0u);
    expected_horiz_vel(0.3f, 20.0f, 0.0f, 0.0f, &exp_vx, &exp_vy);
    NG_CHECK(prop.vy < 0.0f && fabsf(prop.vx - exp_vx) < 1e-5f && fabsf(prop.vy - exp_vy) < 1e-5f);
    NG_CHECK(fabsf(hypotf(prop.vx, prop.vy) - 3.0f) < 1e-4f);

    /* 3. vz sign and 1.0 m/s cap (NED: pos_d = -10 is target 10 m). */
    ng_nav_init(&nav);
    /* Below target altitude (pos_d = -5 m -> alt 5 m): climb => vz < 0, capped at -1.0. */
    t = make_telem(10.0f, 0.0f, -5.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(fabsf(prop.vz + 1.0f) < 1e-5f);

    /* Above target altitude (pos_d = -15 m -> alt 15 m): descend => vz > 0, capped at +1.0. */
    t = make_telem(10.0f, 0.0f, -15.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(fabsf(prop.vz - 1.0f) < 1e-5f);

    /* Proportional vz within cap (pos_d = -11 m -> vz = +0.5). */
    t = make_telem(10.0f, 0.0f, -11.0f, 90u, 90u);
    ng_nav_step(&nav, &t, 1u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(fabsf(prop.vz - 0.5f) < 1e-5f);

    /* 4. Zero proposal on invalid or stale telemetry, and confidence rule. */
    t = make_telem(-10.0f, -10.0f, -5.0f, 40u, 90u);
    faulted = ng_nav_step(&nav, &t, 0u, 0u, 1000000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(conf == 0u);
    NG_CHECK(prop.vx == 0.0f && prop.vy == 0.0f && prop.vz == 0.0f);
    NG_CHECK(prop.yaw_rate == 0.0f && prop.roll == 0.0f && prop.pitch == 0.0f);

    /* Stale (> NG_TELEM_STALE_NS) -> zero proposal. */
    faulted = ng_nav_step(&nav, &t, 1u, NG_TELEM_STALE_NS + 1ull,
                          1000000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(conf == 40u); /* min(gps_quality=40, nav_confidence=90) */
    NG_CHECK(prop.vx == 0.0f && prop.vy == 0.0f && prop.vz == 0.0f);

    /* Exactly NG_TELEM_STALE_NS is still fresh. */
    faulted = ng_nav_step(&nav, &t, 1u, NG_TELEM_STALE_NS,
                          1000000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(conf == 40u);
    NG_CHECK(prop.vx > 0.0f);

    /* 5. Fault modes: NAN, INF, EXTREME active only while now_ns < fault_until_ns. */
    ng_nav_init(&nav);
    t = make_telem(-10.0f, 0.0f, -10.0f, 95u, 95u);

    ng_nav_set_fault(&nav, NG_NAV_FAULT_NAN, 1000000000ull, 500u);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 1499999999ull, &prop, &conf);
    NG_CHECK(faulted == 1);
    NG_CHECK(isnan(prop.vx));
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 1500000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(isfinite(prop.vx));

    ng_nav_set_fault(&nav, NG_NAV_FAULT_INF, 2000000000ull, 500u);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 2499999999ull, &prop, &conf);
    NG_CHECK(faulted == 1);
    NG_CHECK(isinf(prop.vx) && prop.vx > 0.0f);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 2500000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(isfinite(prop.vx));

    ng_nav_set_fault(&nav, NG_NAV_FAULT_EXTREME, 3000000000ull, 500u);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 3499999999ull, &prop, &conf);
    NG_CHECK(faulted == 1);
    NG_CHECK(prop.vx == 50.0f && prop.vy == 0.0f);
    faulted = ng_nav_step(&nav, &t, 1u, 0u, 3500000000ull, &prop, &conf);
    NG_CHECK(faulted == 0);
    NG_CHECK(fabsf(prop.vx - 3.0f) < 1e-5f);

    return ng_test_summary("test_estimator");
}
