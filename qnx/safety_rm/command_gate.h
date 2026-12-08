#ifndef NG_COMMAND_GATE_H
#define NG_COMMAND_GATE_H

/*
 * Command gate: the last thing between an untrusted navigation proposal and
 * the vehicle. Applies state-dependent limits and the non-finite reject.
 * Portable C11, no OS calls, no allocation.
 */

#include "ng_protocol.h"
#include "ng_safety_types.h"

/* Limits per state (defined in command_gate.c from ng_config.h). */
extern const ng_limits_t NG_LIMITS_NORMAL;
extern const ng_limits_t NG_LIMITS_DEGRADED;

/*
 * Check one proposal against the limits of state s.
 *
 * - Any NaN or +/-Inf component -> NG_ACT_HOLD, NG_R_NONFINITE.
 * - INIT / FAILSAFE / LOCKOUT -> NG_ACT_HOLD, NG_R_STATE.
 * - Roll or pitch beyond twice the state limit -> NG_ACT_HOLD, NG_R_ATTITUDE
 *   (a rejection, not a clamp).
 * - Otherwise the horizontal vector is scaled down to max_h keeping its
 *   direction, and vz, yaw_rate, roll and pitch are clamped to their limits.
 *   Values over a limit are clamped, never rejected; values inside the limits
 *   pass untouched. Returns NG_ACT_CLAMP with the first limit hit as *why, or
 *   NG_ACT_PASS with NG_R_NONE.
 *
 * out is always fully written on PASS/CLAMP. *why may be NULL.
 */
ng_action_t ng_gate_check(const ng_proposal_t *p, ng_state_t s,
                          ng_proposal_t *out, ng_reason_t *why);

#endif /* NG_COMMAND_GATE_H */
