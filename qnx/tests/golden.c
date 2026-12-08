/*
 * Cross-language golden vectors for the NavGuard wire codec.
 *
 * Prints the hex of three fixed frames, one per line, in this order:
 *   1. TELEMETRY (the worked example in protocol/protocol.md section 9)
 *   2. PROPOSAL
 *   3. DECISION
 *
 * host/tests/test_ngproto.py encodes the same values with host/ngproto.py and
 * compares the three lines. Any byte-order, layout, rounding or CRC drift
 * between the C and Python codecs breaks this test.
 */

#include <stdint.h>
#include <stdio.h>

#include "ng_protocol.h"

static void print_hex(const uint8_t *buf, size_t n)
{
    size_t i;

    for (i = 0u; i < n; i++)
        printf("%02x", (unsigned)buf[i]);
    printf("\n");
}

int main(void)
{
    uint8_t buf[NG_HEADER_SIZE + NG_TELEMETRY_PAYLOAD + NG_CRC_SIZE];
    size_t n;

    const ng_telemetry_t telemetry = {
        12.5f, -34.25f, -8.0f,
        3.75f, -2.5f, 0.5f,
        120.25f,
        87u, 93u, 0u, 2u,
        0xA5A5u
    };
    const ng_proposal_t proposal = {
        4.5f, -3.25f, 0.75f, 0.5f, 0.1f, -0.2f
    };
    const ng_decision_t decision = {
        1u, 1u, 4u,
        10.0f, 0.0f, 0.0f, 0.0f,
        12345u
    };

    n = ng_encode((uint8_t)NG_MSG_TELEMETRY, 1u, 1700000000000000ull,
                  &telemetry, buf, sizeof buf);
    if (n == 0u)
        return 1;
    print_hex(buf, n);

    n = ng_encode((uint8_t)NG_MSG_PROPOSAL, 7u, 1700000000000001ull,
                  &proposal, buf, sizeof buf);
    if (n == 0u)
        return 1;
    print_hex(buf, n);

    n = ng_encode((uint8_t)NG_MSG_DECISION, 9u, 1700000000000002ull,
                  &decision, buf, sizeof buf);
    if (n == 0u)
        return 1;
    print_hex(buf, n);

    return 0;
}
