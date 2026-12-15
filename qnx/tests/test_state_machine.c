/*
 * Unit tests for the NavGuard safety state machine
 * (qnx/safety_rm/state_machine.*): degradation, failsafe, recovery hold,
 * lockout and the operator reset.
 */

#include <math.h>
#include <string.h>

#include "ng_config.h"
#include "ng_safety_types.h"
#include "ng_test.h"
#include "state_machine.h"

static void health_healthy(ng_health_t *h)
{
    memset(h, 0, sizeof *h);
    h->telem_age_ns = 0;
    h->hb_age_ns = 0;
    h->gps_quality = 90;
    h->nav_confidence = 90;
    h->estimator_health = 0;
    h->worker_alive = 1;
    h->restarts_in_window = 0;
    h->fence_dist_m = 0.0f;
    h->alt_m = 0.0f;
}

/* Run a fresh machine from INIT to NORMAL using fully healthy input. */
static void drive_to_normal(ng_sm_t *sm)
{
    ng_health_t h;
    ng_transition_t tr;

    health_healthy(&h);
    ng_sm_init(sm, NG_ACT_RTL);
    (void)ng_sm_step(sm, &h, 0, &tr);
    (void)ng_sm_step(sm, &h, NG_MS_TO_NS(1000), &tr);
}

static void test_init_requires_hold(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    health_healthy(&h);
    ng_sm_init(&sm, NG_ACT_RTL);
    NG_CHECK(sm.state == NG_ST_INIT);
    NG_CHECK(sm.fallback == NG_ACT_RTL);

    NG_CHECK(ng_sm_step(&sm, &h, 0, &tr) == 0); /* hold starts here */
    NG_CHECK(sm.state == NG_ST_INIT);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(999), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_INIT);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_NORMAL);
    NG_CHECK(tr.from == NG_ST_INIT);
    NG_CHECK(tr.to == NG_ST_NORMAL);
    NG_CHECK(tr.t_ns == NG_MS_TO_NS(1000));
}

/* Stale is strictly greater than the threshold: 500 ms fresh, 501 ms stale. */
static void test_telemetry_stale_boundary(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS; /* exactly 500 ms */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    h.telem_age_ns = NG_TELEM_STALE_NS + 1u; /* 501 ms */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1002), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.from == NG_ST_NORMAL);
    NG_CHECK(tr.to == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_TELEM_STALE);
}

static void test_heartbeat_stale_boundary(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);

    health_healthy(&h);
    h.hb_age_ns = NG_HB_STALE_NS; /* exactly 250 ms */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    h.hb_age_ns = NG_HB_STALE_NS + 1u; /* 251 ms */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1002), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_HB_STALE);
}

static void test_estimator_and_worker_faults(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.estimator_health = 2; /* FAILED */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_EST_FAILED);

    drive_to_normal(&sm);
    health_healthy(&h);
    h.worker_alive = 0;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_WORKER_CRASH);
}

/* INIT is not exempt from the failsafe rules. */
static void test_init_to_failsafe(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    ng_sm_init(&sm, NG_ACT_HOLD);
    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;
    NG_CHECK(ng_sm_step(&sm, &h, 0, &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.from == NG_ST_INIT);
    NG_CHECK(tr.reason == NG_R_TELEM_STALE);
}

static void test_gps_and_confidence_degrade(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.gps_quality = 50; /* exactly 50 is not degraded */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    h.gps_quality = 40;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(tr.from == NG_ST_NORMAL);
    NG_CHECK(tr.reason == NG_R_GPS);

    drive_to_normal(&sm);
    health_healthy(&h);
    h.nav_confidence = 59;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(tr.reason == NG_R_CONF);
}

static void test_degraded_recovers_to_normal_after_hold(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.gps_quality = 40;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);

    health_healthy(&h);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 0); /* hold starts */
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1999), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_DEGRADED);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_NORMAL);
    NG_CHECK(tr.from == NG_ST_DEGRADED);
    NG_CHECK(tr.to == NG_ST_NORMAL);
}

/* FAILSAFE promotes only to DEGRADED, never straight to NORMAL. */
static void test_failsafe_recovery_hold(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    health_healthy(&h);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 0); /* hold starts */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1999), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(tr.from == NG_ST_FAILSAFE);
    NG_CHECK(tr.to == NG_ST_DEGRADED);
}

/*
 * A4 gap audit finding 8: documents current behaviour (no code change).
 * FAILSAFE recovery uses ng_hold_ok(..., 1, ...) so GPS/confidence are not
 * required to leave FAILSAFE; it promotes to DEGRADED only and stays DEGRADED
 * (never NORMAL) while GPS remains degraded.
 */
static void test_failsafe_recovery_ignores_gps_confidence(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    health_healthy(&h);
    h.gps_quality = 30u; /* degraded, but telem/hb/estimator/worker fresh */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 0); /* hold starts */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1999), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(tr.from == NG_ST_FAILSAFE);
    NG_CHECK(tr.to == NG_ST_DEGRADED);

    /* Stays DEGRADED (never NORMAL) while GPS remains below the healthy floor. */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(3000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(4000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
}

/* Review Focus 5: one bad cycle inside the hold restarts the timer. */
static void test_failsafe_flicker_restarts_hold(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    ng_sm_init(&sm, NG_ACT_RTL);
    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;
    NG_CHECK(ng_sm_step(&sm, &h, 0, &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    health_healthy(&h);
    NG_CHECK(ng_sm_step(&sm, &h, 0, &tr) == 0);                    /* hold starts */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(900), &tr) == 0);     /* 900 ms healthy */
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;                       /* one bad cycle */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(910), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    health_healthy(&h);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1000), &tr) == 0);    /* hold restarts */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1999), &tr) == 0);    /* 999 ms since restart */
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000), &tr) == 1);    /* full 1000 ms */
    NG_CHECK(sm.state == NG_ST_DEGRADED);
}

static void test_restarts_force_lockout(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);
    NG_CHECK(tr.from == NG_ST_NORMAL);
    NG_CHECK(tr.to == NG_ST_LOCKOUT);
    NG_CHECK(tr.reason == NG_R_LOCKOUT);
}

/* A4 gap audit finding 2: lockout precedence over a simultaneous failsafe trigger. */
static void test_lockout_precedence_over_failsafe(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u; /* simultaneous failsafe trigger */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);
    NG_CHECK(tr.from == NG_ST_NORMAL);
    NG_CHECK(tr.to == NG_ST_LOCKOUT);
    NG_CHECK(tr.reason == NG_R_LOCKOUT);
}

static void test_lockout_ignores_healthy(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;
    uint64_t t;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    (void)ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    health_healthy(&h);
    for (t = 0; t <= NG_MS_TO_NS(10000); t += NG_LOOP_PERIOD_NS) {
        NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000) + t, &tr) == 0);
    }
    NG_CHECK(sm.state == NG_ST_LOCKOUT);
}

static void test_operator_reset(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    (void)ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    /* Refused while telemetry is stale. */
    health_healthy(&h);
    h.telem_age_ns = NG_TELEM_STALE_NS + 1u;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1100), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    /* Refused while the worker heartbeat is stale. */
    health_healthy(&h);
    h.hb_age_ns = NG_HB_STALE_NS + 1u;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1120), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    /* Refused while the worker is not alive. */
    health_healthy(&h);
    h.worker_alive = 0;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1150), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    health_healthy(&h);
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1200), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.from == NG_ST_LOCKOUT);
    NG_CHECK(tr.to == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_OPERATOR);

    /* No reset outside LOCKOUT. */
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1300), &tr) == 0);
}

static void test_operator_reset_refuses_max_restarts(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    /* Direct fallback path without cleared restart budget must be refused. */
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1100), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    h.restarts_in_window = (uint8_t)(NG_MAX_RESTARTS + 1);
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1110), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    /* Once the restart budget is cleared, reset succeeds and stays out of lockout. */
    h.restarts_in_window = 0u;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1120), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.from == NG_ST_LOCKOUT);
    NG_CHECK(tr.to == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_OPERATOR);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1120), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
}

static void test_estimator_health_strict_est_ok(void)
{
    static const uint8_t bad_vals[] = { 3u, 7u, 255u };
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    /* DEGRADED (1) is acceptable and does not trigger failsafe. */
    drive_to_normal(&sm);
    health_healthy(&h);
    h.estimator_health = NG_ESTIMATOR_DEGRADED;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    /* Any value other than OK or DEGRADED is treated as failed. */
    for (size_t i = 0u; i < sizeof bad_vals / sizeof bad_vals[0]; i++) {
        drive_to_normal(&sm);
        health_healthy(&h);
        h.estimator_health = bad_vals[i];
        NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
        NG_CHECK(sm.state == NG_ST_FAILSAFE);
        NG_CHECK(tr.reason == NG_R_EST_FAILED);
    }

    /* Unknown estimator_health from INIT also failsafe-trips immediately. */
    ng_sm_init(&sm, NG_ACT_HOLD);
    health_healthy(&h);
    h.estimator_health = 7u;
    NG_CHECK(ng_sm_step(&sm, &h, 0, &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_EST_FAILED);

    /* Operator reset also refuses unknown estimator_health values. */
    drive_to_normal(&sm);
    health_healthy(&h);
    h.restarts_in_window = NG_MAX_RESTARTS;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);

    health_healthy(&h);
    h.estimator_health = 7u;
    NG_CHECK(ng_sm_operator_reset(&sm, &h, NG_MS_TO_NS(1100), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_LOCKOUT);
}


static void test_geofence_breach_radius(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.fence_dist_m = 40.0f; /* exactly at radius: not a breach */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    h.fence_dist_m = 40.1f; /* outside radius */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1002), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.from == NG_ST_NORMAL);
    NG_CHECK(tr.to == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);
}

static void test_geofence_breach_altitude(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.alt_m = 30.0f; /* exactly at ceiling: not a breach */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_NORMAL);

    h.alt_m = 30.1f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1002), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);
}

static void test_geofence_breach_nonfinite(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.fence_dist_m = NAN;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);

    drive_to_normal(&sm);
    health_healthy(&h);
    h.alt_m = INFINITY;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);

    drive_to_normal(&sm);
    health_healthy(&h);
    h.fence_dist_m = -INFINITY;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);
}

static void test_geofence_no_recovery_without_margin(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.fence_dist_m = 60.0f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);

    /* Back inside fence but NOT by the 5 m margin (radius-margin = 35 m). */
    health_healthy(&h);
    h.fence_dist_m = 38.0f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0); /* hold blocked */
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2001), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(5000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    /* Altitude margin also required. */
    drive_to_normal(&sm);
    health_healthy(&h);
    h.alt_m = 31.0f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    health_healthy(&h);
    h.alt_m = 28.0f; /* inside ceiling but not by 5 m margin (30-5=25) */
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(5000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
}

static void test_geofence_recovery_after_margin_and_hold(void)
{
    ng_sm_t sm;
    ng_health_t h;
    ng_transition_t tr;

    drive_to_normal(&sm);
    health_healthy(&h);
    h.fence_dist_m = 60.0f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(tr.reason == NG_R_GEOFENCE);

    /* Inside by margin (<= 35 m) and hold for 1000 ms. */
    health_healthy(&h);
    h.fence_dist_m = 35.0f;
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(1001), &tr) == 0); /* hold starts */
    NG_CHECK(sm.state == NG_ST_FAILSAFE);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2000), &tr) == 0);
    NG_CHECK(sm.state == NG_ST_FAILSAFE);

    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_DEGRADED);
    NG_CHECK(tr.from == NG_ST_FAILSAFE);
    NG_CHECK(tr.to == NG_ST_DEGRADED);
    NG_CHECK(tr.reason == NG_R_NONE);

    /* Then normal recovery after another 1000 ms of full health. */
    health_healthy(&h);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(2001), &tr) == 0);
    NG_CHECK(ng_sm_step(&sm, &h, NG_MS_TO_NS(3001), &tr) == 1);
    NG_CHECK(sm.state == NG_ST_NORMAL);
}
int main(void)
{
    test_init_requires_hold();
    test_telemetry_stale_boundary();
    test_heartbeat_stale_boundary();
    test_estimator_and_worker_faults();
    test_init_to_failsafe();
    test_gps_and_confidence_degrade();
    test_degraded_recovers_to_normal_after_hold();
    test_failsafe_recovery_hold();
    test_failsafe_recovery_ignores_gps_confidence();
    test_failsafe_flicker_restarts_hold();
    test_restarts_force_lockout();
    test_lockout_precedence_over_failsafe();
    test_lockout_ignores_healthy();
    test_operator_reset();
    test_operator_reset_refuses_max_restarts();
    test_estimator_health_strict_est_ok();
    test_geofence_breach_radius();
    test_geofence_breach_altitude();
    test_geofence_breach_nonfinite();
    test_geofence_no_recovery_without_margin();
    test_geofence_recovery_after_margin_and_hold();
    return ng_test_summary("test_state_machine");
}
