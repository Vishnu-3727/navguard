#include "nav_estimator.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#include "ng_config.h"

#define NG_NAV_NUM_WPS     4u
#define NG_NAV_WP_RADIUS_M 1.0f
#define NG_NAV_GAIN        0.5f
#define NG_NAV_MAX_H_MPS   3.0f
#define NG_NAV_MAX_V_MPS   1.0f
#define NG_NAV_TARGET_D_M  (-10.0f) /* NED: 10 m altitude = -10 m down */

static const float WP_N[NG_NAV_NUM_WPS] = { 0.0f, 20.0f, 20.0f,  0.0f };
static const float WP_E[NG_NAV_NUM_WPS] = { 0.0f,  0.0f, 20.0f, 20.0f };

void ng_nav_init(ng_nav_t *n)
{
    if (n == NULL)
        return;
    memset(n, 0, sizeof *n);
    n->wp_idx = 0u;
    n->fault_mode = NG_NAV_FAULT_NONE;
    n->fault_until_ns = 0u;
}

void ng_nav_set_fault(ng_nav_t *n, int mode, uint64_t now_ns, uint32_t duration_ms)
{
    if (n == NULL)
        return;
    n->fault_mode = mode;
    if (mode == NG_NAV_FAULT_NONE || duration_ms == 0u) {
        n->fault_until_ns = now_ns;
    } else {
        n->fault_until_ns = now_ns + (uint64_t)duration_ms * 1000000ull;
    }
}

int ng_nav_step(ng_nav_t *n, const ng_telemetry_t *t, uint8_t telem_valid,
                uint64_t telem_age_ns, uint64_t now_ns,
                ng_proposal_t *out, uint8_t *confidence)
{
    if (out != NULL)
        memset(out, 0, sizeof *out);

    if (confidence != NULL) {
        if (!telem_valid || t == NULL) {
            *confidence = 0u;
        } else {
            *confidence = (t->gps_quality < t->nav_confidence)
                              ? t->gps_quality
                              : t->nav_confidence;
        }
    }

    if (n == NULL || out == NULL)
        return 0;

    if (telem_valid && t != NULL && telem_age_ns <= NG_TELEM_STALE_NS) {
        if (n->wp_idx >= NG_NAV_NUM_WPS)
            n->wp_idx = 0u;

        float dn = WP_N[n->wp_idx] - t->pos_n;
        float de = WP_E[n->wp_idx] - t->pos_e;
        float dist = sqrtf(dn * dn + de * de);

        if (dist <= NG_NAV_WP_RADIUS_M) {
            n->wp_idx = (uint8_t)((n->wp_idx + 1u) % NG_NAV_NUM_WPS);
            dn = WP_N[n->wp_idx] - t->pos_n;
            de = WP_E[n->wp_idx] - t->pos_e;
        }

        float vx = NG_NAV_GAIN * dn;
        float vy = NG_NAV_GAIN * de;
        float h_speed = sqrtf(vx * vx + vy * vy);
        if (h_speed > NG_NAV_MAX_H_MPS) {
            float scale = NG_NAV_MAX_H_MPS / h_speed;
            vx *= scale;
            vy *= scale;
        }

        /* NED down-positive: climb (negative vz) when pos_d > -10, descend when < -10. */
        float vz = NG_NAV_GAIN * (NG_NAV_TARGET_D_M - t->pos_d);
        if (vz > NG_NAV_MAX_V_MPS)
            vz = NG_NAV_MAX_V_MPS;
        else if (vz < -NG_NAV_MAX_V_MPS)
            vz = -NG_NAV_MAX_V_MPS;

        out->vx = vx;
        out->vy = vy;
        out->vz = vz;
        out->yaw_rate = 0.0f;
        out->roll = 0.0f;
        out->pitch = 0.0f;
    }

    if (now_ns < n->fault_until_ns) {
        switch (n->fault_mode) {
        case NG_NAV_FAULT_NAN:
            out->vx = NAN;
            return 1;
        case NG_NAV_FAULT_INF:
            out->vx = INFINITY;
            return 1;
        case NG_NAV_FAULT_EXTREME:
            out->vx = 50.0f;
            out->vy = 0.0f;
            return 1;
        default:
            break;
        }
    }

    return 0;
}
