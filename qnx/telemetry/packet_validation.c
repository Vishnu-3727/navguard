/*
 * Telemetry packet validation: RFC 1982 sequence tracking and range checks.
 * Portable C11, no OS calls.
 */

#include <math.h>

#include "ng_config.h"
#include "packet_validation.h"

/* Half the sequence space: a forward distance at least this large is
 * interpreted as the packet being older (RFC 1982 ambiguity resolved as old). */
#define NG_SEQ_HALF 0x80000000u

/* Field limits (Fixed values in the plan; host simulator stays inside). */
#define NG_POS_LIMIT_M   10000.0f
#define NG_VEL_LIMIT_MPS 100.0f
#define NG_ALT_MIN_M     (-100.0f)
#define NG_ALT_MAX_M     5000.0f
#define NG_QUALITY_MAX   100
#define NG_HEALTH_MAX    2
#define NG_FLIGHT_MODE_MAX 5

static int ng_finite(float v)
{
    return isfinite((double)v) ? 1 : 0;
}

static int ng_within(float v, float lo, float hi)
{
    return (v >= lo && v <= hi) ? 1 : 0;
}

int ng_seq_check(ng_seq_tracker_t *t, uint32_t seq)
{
    uint32_t delta;

    if (t == NULL)
        return NG_SEQ_OLD;

    if (!t->have_last) {
        t->have_last = 1;
        t->last_seq = seq;
        return NG_SEQ_OK;
    }

    delta = seq - t->last_seq; /* wraps modulo 2^32 by design */
    if (delta == 0u)
        return NG_SEQ_DUPLICATE;
    if (delta >= NG_SEQ_HALF)
        return NG_SEQ_OLD;

    t->last_seq = seq;
    return NG_SEQ_OK;
}

int ng_freshness_check(const ng_seq_tracker_t *t, uint64_t t_us)
{
    if (t == NULL || !t->have_last)
        return NG_SEQ_OK;

    /* A newer sender timestamp is always fresh; the unsigned subtraction
     * would otherwise underflow and look enormous. */
    if (t->last_t_us <= t_us)
        return NG_SEQ_OK;

    if ((t->last_t_us - t_us) > NG_STALE_SENDER_US)
        return NG_SEQ_STALE;

    return NG_SEQ_OK;
}

int ng_telemetry_ranges_ok(const ng_telemetry_t *t)
{
    if (t == NULL)
        return NG_E_RANGE;

    if (!ng_finite(t->pos_n) || !ng_finite(t->pos_e) ||
        !ng_finite(t->pos_d) || !ng_finite(t->vel_n) ||
        !ng_finite(t->vel_e) || !ng_finite(t->vel_d) ||
        !ng_finite(t->alt_m))
        return NG_E_NONFINITE;

    if (!ng_within(t->pos_n, -NG_POS_LIMIT_M, NG_POS_LIMIT_M) ||
        !ng_within(t->pos_e, -NG_POS_LIMIT_M, NG_POS_LIMIT_M) ||
        !ng_within(t->pos_d, -NG_POS_LIMIT_M, NG_POS_LIMIT_M))
        return NG_E_RANGE;

    if (!ng_within(t->vel_n, -NG_VEL_LIMIT_MPS, NG_VEL_LIMIT_MPS) ||
        !ng_within(t->vel_e, -NG_VEL_LIMIT_MPS, NG_VEL_LIMIT_MPS) ||
        !ng_within(t->vel_d, -NG_VEL_LIMIT_MPS, NG_VEL_LIMIT_MPS))
        return NG_E_RANGE;

    if (!ng_within(t->alt_m, NG_ALT_MIN_M, NG_ALT_MAX_M))
        return NG_E_RANGE;

    if (t->gps_quality > NG_QUALITY_MAX ||
        t->nav_confidence > NG_QUALITY_MAX)
        return NG_E_RANGE;

    if (t->estimator_health > NG_HEALTH_MAX)
        return NG_E_RANGE;

    if (t->flight_mode > NG_FLIGHT_MODE_MAX)
        return NG_E_RANGE;

    return NG_OK;
}
