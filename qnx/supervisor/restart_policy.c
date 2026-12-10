#include "restart_policy.h"

#include <string.h>

static int in_window(uint64_t ts_ns, uint64_t now_ns)
{
    if (now_ns < ts_ns)
        return 1;
    return (now_ns - ts_ns) <= NG_RESTART_WINDOW_NS;
}

void ng_restart_operator_reset(ng_restart_t *r)
{
    if (r == NULL)
        return;
    memset(r, 0, sizeof *r);
}

int ng_restart_request(ng_restart_t *r, uint64_t now_ns)
{
    if (r == NULL || r->locked)
        return 0;

    uint8_t kept = 0u;
    for (uint8_t i = 0u; i < r->count && i < (uint8_t)NG_MAX_RESTARTS; i++) {
        if (in_window(r->timestamps[i], now_ns))
            r->timestamps[kept++] = r->timestamps[i];
    }
    r->count = kept;

    if (r->count < (uint8_t)NG_MAX_RESTARTS)
        r->timestamps[r->count++] = now_ns;

    if (r->count >= (uint8_t)NG_MAX_RESTARTS) {
        r->locked = 1u;
        return 0;
    }
    return 1;
}

int ng_restart_allow_quarantine(ng_restart_t *r)
{
    if (r == NULL || !r->locked || r->quarantine_used)
        return 0;
    r->quarantine_used = 1u;
    return 1;
}

uint8_t ng_restart_count(const ng_restart_t *r, uint64_t now_ns)
{
    if (r == NULL)
        return 0u;
    if (r->locked)
        return (uint8_t)NG_MAX_RESTARTS;

    uint8_t active = 0u;
    for (uint8_t i = 0u; i < r->count && i < (uint8_t)NG_MAX_RESTARTS; i++) {
        if (in_window(r->timestamps[i], now_ns))
            active++;
    }
    return active;
}

int ng_hb_expired(uint64_t last_hb_ns, uint64_t now_ns, uint64_t deadline_ns)
{
    if (last_hb_ns == 0u || now_ns <= last_hb_ns)
        return 0;
    return (now_ns - last_hb_ns) > deadline_ns ? 1 : 0;
}
