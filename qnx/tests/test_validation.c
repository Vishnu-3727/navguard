/*
 * Unit tests for telemetry packet validation (qnx/telemetry/packet_validation.*):
 * sequence tracking with RFC 1982 serial-number arithmetic, and field range
 * checks on decoded telemetry.
 */

#include <math.h>
#include <stdint.h>
#include <string.h>

#include "ng_config.h"
#include "ng_protocol.h"
#include "ng_test.h"
#include "packet_validation.h"

static void telemetry_healthy(ng_telemetry_t *t)
{
    memset(t, 0, sizeof *t);
    t->pos_n = 10.0f;
    t->pos_e = -10.0f;
    t->pos_d = 2.0f;
    t->vel_n = 1.0f;
    t->vel_e = -1.0f;
    t->vel_d = 0.0f;
    t->alt_m = 100.0f;
    t->gps_quality = 90u;
    t->nav_confidence = 90u;
    t->estimator_health = 0u;
    t->flight_mode = 2u;
    t->status_flags = 0u;
}

static void test_first_packet_ok(void)
{
    ng_seq_tracker_t t;

    memset(&t, 0, sizeof t);
    NG_CHECK(ng_seq_check(&t, 1u) == NG_SEQ_OK);
    NG_CHECK(t.have_last == 1);
    NG_CHECK(t.last_seq == 1u);
}

static void test_duplicate_and_old(void)
{
    ng_seq_tracker_t t;

    memset(&t, 0, sizeof t);
    NG_CHECK(ng_seq_check(&t, 100u) == NG_SEQ_OK);
    NG_CHECK(ng_seq_check(&t, 100u) == NG_SEQ_DUPLICATE);
    NG_CHECK(ng_seq_check(&t, 99u) == NG_SEQ_OLD);
    /* Rejected sequence numbers must not advance the tracker. */
    NG_CHECK(t.last_seq == 100u);
    NG_CHECK(ng_seq_check(&t, 101u) == NG_SEQ_OK);
    NG_CHECK(t.last_seq == 101u);
}

/* Review Focus 3: 0xFFFFFFFF -> 0 is newer, not old. */
static void test_sequence_wrap(void)
{
    ng_seq_tracker_t t;

    memset(&t, 0, sizeof t);
    NG_CHECK(ng_seq_check(&t, 0xFFFFFFFFu) == NG_SEQ_OK);
    NG_CHECK(ng_seq_check(&t, 0u) == NG_SEQ_OK);
    NG_CHECK(t.last_seq == 0u);
    NG_CHECK(ng_seq_check(&t, 1u) == NG_SEQ_OK);
    NG_CHECK(ng_seq_check(&t, 0xFFFFFFFEu) == NG_SEQ_OLD);
}

/* Sender-timestamp freshness: strictly more than 500 ms older than the last
 * accepted packet is stale; exactly 500 ms is still fresh. */
static void test_freshness_check(void)
{
    ng_seq_tracker_t t;

    /* Empty tracker: nothing to compare against, always fresh. */
    memset(&t, 0, sizeof t);
    NG_CHECK(ng_freshness_check(&t, 1000u) == NG_SEQ_OK);

    t.have_last = 1;
    t.last_seq = 7u;
    t.last_t_us = 2000000u;

    /* Exactly 500 ms older: fresh (the limit is not inclusive). */
    NG_CHECK(ng_freshness_check(&t, 2000000u - NG_STALE_SENDER_US) ==
             NG_SEQ_OK);

    /* 500.001 ms older: stale. */
    NG_CHECK(ng_freshness_check(&t,
                                2000000u - NG_STALE_SENDER_US - 1u) ==
             NG_SEQ_STALE);

    /* A newer sender timestamp is fresh (no unsigned underflow). */
    NG_CHECK(ng_freshness_check(&t, 2500000u) == NG_SEQ_OK);

    /* The tracker is read-only; the check never advances it. */
    NG_CHECK(t.last_t_us == 2000000u);
    NG_CHECK(t.last_seq == 7u);
}

static void test_ranges_healthy(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);
}

static void test_nan_velocity(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.vel_e = NAN;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_NONFINITE);
}

static void test_inf_position(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.pos_n = INFINITY;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_NONFINITE);

    telemetry_healthy(&t);
    t.alt_m = -INFINITY;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_NONFINITE);
}

static void test_gps_quality_range(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.gps_quality = 100u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.gps_quality = 101u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);

    telemetry_healthy(&t);
    t.nav_confidence = 101u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);
}

static void test_altitude_range(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.alt_m = 5000.0f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.alt_m = 5000.5f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);

    telemetry_healthy(&t);
    t.alt_m = -100.0f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.alt_m = -100.5f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);
}

static void test_position_and_velocity_range(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.pos_e = 10000.0f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.pos_e = 10000.5f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);

    telemetry_healthy(&t);
    t.vel_d = -100.0f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.vel_d = -100.5f;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);
}

static void test_enum_field_ranges(void)
{
    ng_telemetry_t t;

    telemetry_healthy(&t);
    t.estimator_health = 2u;
    t.flight_mode = 5u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_OK);

    t.estimator_health = 3u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);

    telemetry_healthy(&t);
    t.flight_mode = 6u;
    NG_CHECK(ng_telemetry_ranges_ok(&t) == NG_E_RANGE);
}

int main(void)
{
    test_first_packet_ok();
    test_duplicate_and_old();
    test_sequence_wrap();
    test_freshness_check();
    test_ranges_healthy();
    test_nan_velocity();
    test_inf_position();
    test_gps_quality_range();
    test_altitude_range();
    test_position_and_velocity_range();
    test_enum_field_ranges();
    return ng_test_summary("test_validation");
}
