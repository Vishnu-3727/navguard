#ifndef NG_NAV_ESTIMATOR_H
#define NG_NAV_ESTIMATOR_H

/*
 * Deterministic navigation estimator.
 *
 * Flies a repeating 20 m square at 10 m altitude starting at the origin:
 * (0,0) -> (20,0) -> (20,20) -> (0,20), north/east in metres.
 * Portable C11, no OS calls, no allocation.
 */

#include <stdint.h>

#include "ng_protocol.h"

enum ng_nav_fault {
    NG_NAV_FAULT_NONE    = 0,
    NG_NAV_FAULT_NAN     = 1,
    NG_NAV_FAULT_INF     = 2,
    NG_NAV_FAULT_EXTREME = 3
};

typedef struct {
    uint8_t  wp_idx;
    int      fault_mode;
    uint64_t fault_until_ns;
} ng_nav_t;

/* Initialise estimator state at waypoint 0 with no active fault. */
void ng_nav_init(ng_nav_t *n);

/*
 * Arm a deterministic fault mode (NG_NAV_FAULT_*) for duration_ms starting
 * from now_ns.
 */
void ng_nav_set_fault(ng_nav_t *n, int mode, uint64_t now_ns, uint32_t duration_ms);

/*
 * Compute the next navigation proposal from telemetry.
 * Produces a zero proposal if telemetry is invalid or older than
 * NG_TELEM_STALE_NS. Sets *confidence = min(gps_quality, nav_confidence)
 * when telemetry is valid, or 0 otherwise.
 * Returns 1 when an active fault mode altered the output, 0 normally.
 */
int ng_nav_step(ng_nav_t *n, const ng_telemetry_t *t, uint8_t telem_valid,
                uint64_t telem_age_ns, uint64_t now_ns,
                ng_proposal_t *out, uint8_t *confidence);

#endif /* NG_NAV_ESTIMATOR_H */
