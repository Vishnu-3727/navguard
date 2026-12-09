/*
 * Unit tests for the NavGuard wire codec (qnx/common/ng_protocol.*).
 * Framing, big-endian packing, CRC32 and strict length/version/type checks.
 */

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "ng_protocol.h"
#include "ng_test.h"

static void telemetry_sample(ng_telemetry_t *t)
{
    t->pos_n = 12.5f;
    t->pos_e = -34.25f;
    t->pos_d = -8.0f;
    t->vel_n = 3.75f;
    t->vel_e = -2.5f;
    t->vel_d = 0.5f;
    t->alt_m = 120.25f;
    t->gps_quality = 87u;
    t->nav_confidence = 93u;
    t->estimator_health = 0u;
    t->flight_mode = 2u;
    t->status_flags = 0xA5A5u;
}

static void proposal_sample(ng_proposal_t *p)
{
    p->vx = 1.5f;
    p->vy = -0.25f;
    p->vz = 0.75f;
    p->yaw_rate = 0.125f;
    p->roll = -0.0625f;
    p->pitch = 0.03125f;
}

/* CRC32/IEEE of the ASCII string 123456789. */
static void test_crc32_known_vector(void)
{
    static const char s[] = "123456789";
    NG_CHECK(ng_crc32((const uint8_t *)s, 9u) == 0xCBF43926u);
}

/* Encoding a telemetry frame must start with 4E 47 01 01 (big-endian magic,
 * version 1, msg_type 1). */
static void test_encode_header_bytes(void)
{
    ng_telemetry_t t;
    uint8_t buf[64];
    size_t n;

    telemetry_sample(&t);
    n = ng_encode(NG_MSG_TELEMETRY, 7u, 1000u, &t, buf, sizeof buf);
    NG_CHECK(n == 60u);
    NG_CHECK(buf[0] == 0x4Eu);
    NG_CHECK(buf[1] == 0x47u);
    NG_CHECK(buf[2] == 0x01u);
    NG_CHECK(buf[3] == 0x01u);
}

/* Encode -> decode -> compare every field. */
static void test_telemetry_roundtrip(void)
{
    ng_telemetry_t in;
    ng_telemetry_t out;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;
    int rc;

    telemetry_sample(&in);
    n = ng_encode(NG_MSG_TELEMETRY, 0x11223344u, 0x0102030405060708ull,
                  &in, buf, sizeof buf);
    NG_CHECK(n == 60u);

    rc = ng_decode(buf, n, &h, &payload);
    NG_CHECK(rc == NG_OK);
    NG_CHECK(h.magic == NG_MAGIC);
    NG_CHECK(h.version == NG_PROTO_VERSION);
    NG_CHECK(h.msg_type == (uint8_t)NG_MSG_TELEMETRY);
    NG_CHECK(h.seq == 0x11223344u);
    NG_CHECK(h.t_us == 0x0102030405060708ull);
    NG_CHECK(h.payload_len == 36u);
    NG_CHECK(h.reserved == 0u);
    NG_CHECK(payload != NULL);
    if (payload == NULL)
        return;

    rc = ng_decode_telemetry(payload, h.payload_len, &out);
    NG_CHECK(rc == NG_OK);
    NG_CHECK(out.pos_n == in.pos_n);
    NG_CHECK(out.pos_e == in.pos_e);
    NG_CHECK(out.pos_d == in.pos_d);
    NG_CHECK(out.vel_n == in.vel_n);
    NG_CHECK(out.vel_e == in.vel_e);
    NG_CHECK(out.vel_d == in.vel_d);
    NG_CHECK(out.alt_m == in.alt_m);
    NG_CHECK(out.gps_quality == in.gps_quality);
    NG_CHECK(out.nav_confidence == in.nav_confidence);
    NG_CHECK(out.estimator_health == in.estimator_health);
    NG_CHECK(out.flight_mode == in.flight_mode);
    NG_CHECK(out.status_flags == in.status_flags);
}

static void test_proposal_roundtrip(void)
{
    ng_proposal_t in;
    ng_proposal_t out;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;

    proposal_sample(&in);
    n = ng_encode(NG_MSG_PROPOSAL, 5u, 9u, &in, buf, sizeof buf);
    NG_CHECK(n == 48u);
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_OK);
    NG_CHECK(h.payload_len == 24u);
    NG_CHECK(payload != NULL);
    if (payload == NULL)
        return;
    NG_CHECK(ng_decode_proposal(payload, h.payload_len, &out) == NG_OK);
    NG_CHECK(out.vx == in.vx);
    NG_CHECK(out.vy == in.vy);
    NG_CHECK(out.vz == in.vz);
    NG_CHECK(out.yaw_rate == in.yaw_rate);
    NG_CHECK(out.roll == in.roll);
    NG_CHECK(out.pitch == in.pitch);
}

/* One byte cannot even carry a header. */
static void test_short_buffer(void)
{
    uint8_t b = 0x4Eu;
    ng_header_t h;
    const uint8_t *payload = NULL;

    NG_CHECK(ng_decode(&b, 1u, &h, &payload) == NG_E_SHORT);
}

/* Wrong magic is rejected before the CRC is examined. */
static void test_wrong_magic(void)
{
    ng_telemetry_t t;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;

    telemetry_sample(&t);
    n = ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, buf, sizeof buf);
    buf[0] = (uint8_t)(buf[0] ^ 0xFFu);
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_E_MAGIC);
}

/* Version 2 is rejected. */
static void test_wrong_version(void)
{
    ng_telemetry_t t;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;

    telemetry_sample(&t);
    n = ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, buf, sizeof buf);
    buf[2] = 2u;
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_E_VERSION);
}

/* Unknown message type 9 is rejected. */
static void test_bad_type(void)
{
    ng_telemetry_t t;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;

    telemetry_sample(&t);
    n = ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, buf, sizeof buf);
    buf[3] = 9u;
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_E_TYPE);
}

/* payload_len claims 36 but the datagram is header-only (20 bytes). */
static void test_lying_payload_len(void)
{
    uint8_t buf[20];
    ng_header_t h;
    const uint8_t *payload = NULL;

    memset(buf, 0, sizeof buf);
    buf[0] = 0x4Eu;
    buf[1] = 0x47u;
    buf[2] = 0x01u;
    buf[3] = 0x01u;
    buf[16] = 0x00u;
    buf[17] = 36u;
    NG_CHECK(ng_decode(buf, 20u, &h, &payload) == NG_E_LEN);
}

/* A single flipped payload byte must fail the CRC. */
static void test_crc_mismatch(void)
{
    ng_telemetry_t t;
    ng_header_t h;
    const uint8_t *payload = NULL;
    uint8_t buf[64];
    size_t n;

    telemetry_sample(&t);
    n = ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, buf, sizeof buf);
    buf[24] = (uint8_t)(buf[24] ^ 0x01u);
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_E_CRC);
}

/* An oversized datagram (65507 bytes, the UDP maximum) is rejected and the
 * decoder must not read beyond the declared frame. */
static void test_oversized_datagram(void)
{
    static uint8_t big[65507];
    ng_telemetry_t t;
    ng_header_t h;
    const uint8_t *payload = NULL;
    size_t n;

    telemetry_sample(&t);
    memset(big, 0, sizeof big);
    n = ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, big, sizeof big);
    NG_CHECK(n == 60u);
    NG_CHECK(ng_decode(big, sizeof big, &h, &payload) == NG_E_LEN);
}

/* Not enough capacity must write nothing and return 0. */
static void test_encode_cap_too_small(void)
{
    ng_telemetry_t t;
    uint8_t buf[10];

    telemetry_sample(&t);
    NG_CHECK(ng_encode(NG_MSG_TELEMETRY, 1u, 2u, &t, buf, sizeof buf) == 0u);
}

/* STATUS frame encodes text without NUL, round-trips via ng_decode, and
 * returns 0 when cap is too small. */
static void test_status_roundtrip(void)
{
    static const char msg[] = "state=NORMAL fallback=HOLD seq=42";
    uint8_t buf[128];
    uint8_t small[24];
    ng_header_t h;
    const uint8_t *payload = NULL;
    size_t n;

    n = ng_encode_status(12u, 3456u, msg, buf, sizeof buf);
    NG_CHECK(n == (size_t)NG_HEADER_SIZE + strlen(msg) + (size_t)NG_CRC_SIZE);
    NG_CHECK(ng_decode(buf, n, &h, &payload) == NG_OK);
    NG_CHECK(h.msg_type == (uint8_t)NG_MSG_STATUS);
    NG_CHECK(h.seq == 12u);
    NG_CHECK(h.t_us == 3456u);
    NG_CHECK(h.payload_len == strlen(msg));
    NG_CHECK(payload != NULL);
    if (payload != NULL)
        NG_CHECK(memcmp(payload, msg, strlen(msg)) == 0);

    NG_CHECK(ng_encode_status(12u, 3456u, msg, small, sizeof small) == 0u);
}

int main(void)
{
    test_crc32_known_vector();
    test_encode_header_bytes();
    test_telemetry_roundtrip();
    test_proposal_roundtrip();
    test_short_buffer();
    test_wrong_magic();
    test_wrong_version();
    test_bad_type();
    test_lying_payload_len();
    test_crc_mismatch();
    test_oversized_datagram();
    test_encode_cap_too_small();
    test_status_roundtrip();
    return ng_test_summary("test_protocol");
}
