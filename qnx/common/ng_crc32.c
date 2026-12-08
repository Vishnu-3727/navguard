/*
 * CRC-32/IEEE-802.3 (reflected polynomial 0xEDB88320, init 0xFFFFFFFF,
 * final xor 0xFFFFFFFF). Identical to Python's zlib.crc32, so the host and
 * the QNX side can cross-check frames. Bitwise implementation: no table, no
 * allocation, small enough for the safety loop's cache footprint.
 */

#include "ng_protocol.h"

uint32_t ng_crc32(const uint8_t *p, size_t n)
{
    uint32_t crc = 0xFFFFFFFFu;
    size_t i;
    int bit;

    if (p == NULL)
        return 0u;

    for (i = 0u; i < n; i++) {
        crc ^= (uint32_t)p[i];
        for (bit = 0; bit < 8; bit++) {
            uint32_t mask = 0u - (crc & 1u);
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return crc ^ 0xFFFFFFFFu;
}
