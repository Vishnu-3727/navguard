#include <stdint.h>

#include "ng_config.h"
#include "ng_test.h"
#include "restart_policy.h"

#define SEC_NS(s) ((uint64_t)(s) * 1000000000ull)

int main(void)
{
    ng_restart_t r;
    ng_restart_operator_reset(&r);

    /* Initial state: 0 restarts, unlocked. */
    NG_CHECK(ng_restart_count(&r, SEC_NS(1)) == 0u);
    NG_CHECK(r.locked == 0u);

    /* 1. Two crashes allowed, 3rd locks. */
    NG_CHECK(ng_restart_request(&r, SEC_NS(10)) == 1);
    NG_CHECK(ng_restart_count(&r, SEC_NS(10)) == 1u);
    NG_CHECK(r.locked == 0u);

    NG_CHECK(ng_restart_request(&r, SEC_NS(20)) == 1);
    NG_CHECK(ng_restart_count(&r, SEC_NS(20)) == 2u);
    NG_CHECK(r.locked == 0u);

    /* 3rd crash inside window -> locks and returns 0. */
    NG_CHECK(ng_restart_request(&r, SEC_NS(30)) == 0);
    NG_CHECK(r.locked == 1u);
    NG_CHECK(ng_restart_count(&r, SEC_NS(30)) == (uint8_t)NG_MAX_RESTARTS);

    /* 2. Locked stays locked until operator reset, even 120 s later.
     * Quarantine respawn is allowed exactly once while locked. */
    NG_CHECK(ng_restart_request(&r, SEC_NS(150)) == 0);
    NG_CHECK(ng_restart_count(&r, SEC_NS(150)) == (uint8_t)NG_MAX_RESTARTS);
    NG_CHECK(r.locked == 1u);
    NG_CHECK(r.quarantine_used == 0u);
    NG_CHECK(ng_restart_allow_quarantine(&r) == 1);
    NG_CHECK(r.quarantine_used == 1u);
    NG_CHECK(ng_restart_allow_quarantine(&r) == 0);
    NG_CHECK(ng_restart_count(&r, SEC_NS(150)) == (uint8_t)NG_MAX_RESTARTS);

    /* 3. Operator reset clears everything and allows restarts again. */
    ng_restart_operator_reset(&r);
    NG_CHECK(r.locked == 0u);
    NG_CHECK(r.quarantine_used == 0u);
    NG_CHECK(ng_restart_allow_quarantine(&r) == 0);
    NG_CHECK(ng_restart_count(&r, SEC_NS(151)) == 0u);
    NG_CHECK(ng_restart_request(&r, SEC_NS(151)) == 1);
    NG_CHECK(ng_restart_count(&r, SEC_NS(151)) == 1u);

    /* 4. Window expiry frees slots (61 s later). */
    ng_restart_operator_reset(&r);
    NG_CHECK(ng_restart_request(&r, SEC_NS(100)) == 1);
    NG_CHECK(ng_restart_request(&r, SEC_NS(105)) == 1);
    NG_CHECK(ng_restart_count(&r, SEC_NS(105)) == 2u);

    /* At t = 160 s (exactly 60 s after 100 s), both are still in window. */
    NG_CHECK(ng_restart_count(&r, SEC_NS(160)) == 2u);

    /* At t = 161 s (61 s after 100 s), the 100 s slot has expired; 105 s remains. */
    NG_CHECK(ng_restart_count(&r, SEC_NS(161)) == 1u);
    NG_CHECK(ng_restart_request(&r, SEC_NS(161)) == 1);
    NG_CHECK(ng_restart_count(&r, SEC_NS(161)) == 2u);
    NG_CHECK(r.locked == 0u);

    /* 61 s after both (t = 225 s), all slots are expired. */
    NG_CHECK(ng_restart_count(&r, SEC_NS(225)) == 0u);

    /* 5. Heartbeat deadline helper: startup grace & exact boundary. */
    uint64_t deadline = NG_MS_TO_NS(400u);
    NG_CHECK(ng_hb_expired(0u, SEC_NS(1000), deadline) == 0);
    NG_CHECK(ng_hb_expired(SEC_NS(10), SEC_NS(10), deadline) == 0);
    NG_CHECK(ng_hb_expired(SEC_NS(10), SEC_NS(10) + deadline, deadline) == 0);
    NG_CHECK(ng_hb_expired(SEC_NS(10), SEC_NS(10) + deadline + 1ull, deadline) == 1);

    return ng_test_summary("test_restart_policy");
}
