#ifndef NG_SAFETY_TICK_H
#define NG_SAFETY_TICK_H

/*
 * One period of the safety loop, factored out of safety_rm so it can be
 * unit-tested on the host. Portable C11, no OS calls, no allocation.
 */

#include <stdint.h>

#include "ng_protocol.h"
#include "ng_safety_types.h"
#include "state_machine.h"

#define NG_TIMING_RING_LEN 256u

typedef struct {
    uint8_t       has_telem;
    uint64_t      telem_rx_ns;
    uint8_t       gps_quality;
    uint8_t       nav_confidence;
    uint8_t       estimator_health;
    uint64_t      hb_ns;              /* 0 = no heartbeat yet */
    uint8_t       worker_alive;
    uint8_t       restarts_in_window;
    uint8_t       has_proposal;
    uint64_t      proposal_rx_ns;
    ng_proposal_t proposal;
    float         fence_dist_m;       /* horizontal distance from home origin */
    float         alt_m;              /* altitude above home (m) */
} ng_tick_in_t;

typedef struct {
    uint64_t ticks;
    uint64_t misses;
    uint64_t last_exec_ns;
    uint64_t max_exec_ns;
    uint64_t last_period_ns;
    uint64_t min_period_ns;
    uint64_t max_period_ns;
    uint64_t max_lateness_ns;
    uint64_t late_hist[6]; /* <100, 100-249, 250-499, 500-749, 750-999, >=1000 us */
    uint32_t ring[NG_TIMING_RING_LEN]; /* exec times in ns, saturated at UINT32_MAX */
    uint32_t ring_head;
    uint64_t window_ticks; /* ticks since last NG_DCMD_RESET_TIMING */
} ng_timing_t;

/*
 * Execute one safety-loop tick: compute ages, step the state machine, and
 * produce the gated decision in *out.
 * Returns what ng_sm_step returned (1 when the state changed, *tr filled).
 */
int ng_safety_tick(ng_sm_t *sm, const ng_tick_in_t *in, uint64_t now_ns,
                   uint32_t loop_seq, ng_decision_t *out, ng_transition_t *tr);

void ng_timing_init(ng_timing_t *t);

/*
 * Record timing for one completed tick.
 * period_ns is 0 on the first tick and is then not counted in min/max.
 * A deadline miss is lateness_ns + exec_ns > NG_LOOP_PERIOD_NS.
 */
void ng_timing_record(ng_timing_t *t, uint64_t period_ns,
                      uint64_t lateness_ns, uint64_t exec_ns);

#endif /* NG_SAFETY_TICK_H */
