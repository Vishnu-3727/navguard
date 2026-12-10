#ifndef NG_RESTART_POLICY_H
#define NG_RESTART_POLICY_H

/*
 * Bounded worker restart policy and heartbeat deadline helper.
 *
 * Portable C11, no OS calls, no dynamic allocation. Keeps the timestamps of
 * the last NG_MAX_RESTARTS restarts inside a 60-second sliding window.
 * The NG_MAX_RESTARTS-th failure inside the window locks the policy until
 * an operator reset clears it.
 */

#include <stdint.h>

#include "ng_config.h"

#define NG_RESTART_WINDOW_NS NG_MS_TO_NS(60000u)

typedef struct {
    uint64_t timestamps[NG_MAX_RESTARTS];
    uint8_t  count;
    uint8_t  locked;
    uint8_t  quarantine_used;
} ng_restart_t;

/* Initialize/clear the restart policy state. */
void ng_restart_operator_reset(ng_restart_t *r);

/*
 * Drop timestamps older than NG_RESTART_WINDOW_NS, record this restart,
 * and return 1 if a restart is allowed or 0 if locked.
 *
 * When the count inside the window reaches NG_MAX_RESTARTS (3rd failure),
 * the policy locks and returns 0. A locked policy never allows a normal
 * restart until ng_restart_operator_reset() is called.
 */
int ng_restart_request(ng_restart_t *r, uint64_t now_ns);

/*
 * Consume the single quarantine respawn allowed while locked so health
 * inputs can become fresh before an operator reset. Returns 1 once per
 * lockout, 0 if unlocked or already used.
 */
int ng_restart_allow_quarantine(ng_restart_t *r);

/*
 * Return the number of restarts currently inside the window, or
 * NG_MAX_RESTARTS while locked.
 */
uint8_t ng_restart_count(const ng_restart_t *r, uint64_t now_ns);

/*
 * Return 1 if the worker heartbeat has expired (strictly greater than
 * deadline_ns), 0 otherwise. Startup grace: returns 0 when last_hb_ns == 0.
 */
int ng_hb_expired(uint64_t last_hb_ns, uint64_t now_ns, uint64_t deadline_ns);

#endif /* NG_RESTART_POLICY_H */
