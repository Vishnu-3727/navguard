/*
 * NavGuard wire codec. Portable C11, no OS calls, no allocation.
 *
 * Wire layout (all big-endian):
 *   [0..19]   header
 *   [20..]    payload (payload_len bytes)
 *   [..+4]    u32 crc32 over header+payload
 *
 * Bytes are packed one field at a time; wire buffers are never cast to
 * structs, so padding and host endianness cannot leak onto the wire.
 */

#include "ng_protocol.h"

#include <string.h>

_Static_assert(sizeof(float) == 4u, "IEEE-754 binary32 float required");
_Static_assert(sizeof(ng_telemetry_t) == NG_TELEMETRY_PAYLOAD,
               "telemetry struct must match wire payload size");
_Static_assert(sizeof(ng_proposal_t) == NG_PROPOSAL_PAYLOAD,
               "proposal struct must match wire payload size");
_Static_assert(sizeof(ng_decision_t) == NG_DECISION_PAYLOAD,
               "decision struct must match wire payload size");

static void put_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)(v & 0xFFu);
}

static void put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)((v >> 16) & 0xFFu);
    p[2] = (uint8_t)((v >> 8) & 0xFFu);
    p[3] = (uint8_t)(v & 0xFFu);
}

static void put_u64(uint8_t *p, uint64_t v)
{
    put_u32(p, (uint32_t)(v >> 32));
    put_u32(p + 4, (uint32_t)(v & 0xFFFFFFFFu));
}

static uint16_t get_u16(const uint8_t *p)
{
    return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
}

static uint32_t get_u32(const uint8_t *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static uint64_t get_u64(const uint8_t *p)
{
    return ((uint64_t)get_u32(p) << 32) | (uint64_t)get_u32(p + 4);
}

static void put_f32(uint8_t *p, float f)
{
    uint32_t bits = 0u;
    memcpy(&bits, &f, sizeof bits);
    put_u32(p, bits);
}

static float get_f32(const uint8_t *p)
{
    uint32_t bits = get_u32(p);
    float f = 0.0f;
    memcpy(&f, &bits, sizeof f);
    return f;
}

static size_t payload_size_for(uint8_t msg_type)
{
    switch (msg_type) {
    case (uint8_t)NG_MSG_TELEMETRY:
        return NG_TELEMETRY_PAYLOAD;
    case (uint8_t)NG_MSG_PROPOSAL:
        return NG_PROPOSAL_PAYLOAD;
    case (uint8_t)NG_MSG_DECISION:
        return NG_DECISION_PAYLOAD;
    default:
        return 0u;
    }
}

static void pack_telemetry(const ng_telemetry_t *t, uint8_t *p)
{
    put_f32(p + 0, t->pos_n);
    put_f32(p + 4, t->pos_e);
    put_f32(p + 8, t->pos_d);
    put_f32(p + 12, t->vel_n);
    put_f32(p + 16, t->vel_e);
    put_f32(p + 20, t->vel_d);
    put_f32(p + 24, t->alt_m);
    p[28] = t->gps_quality;
    p[29] = t->nav_confidence;
    p[30] = t->estimator_health;
    p[31] = t->flight_mode;
    put_u32(p + 32, t->status_flags);
}

static void pack_proposal(const ng_proposal_t *pr, uint8_t *p)
{
    put_f32(p + 0, pr->vx);
    put_f32(p + 4, pr->vy);
    put_f32(p + 8, pr->vz);
    put_f32(p + 12, pr->yaw_rate);
    put_f32(p + 16, pr->roll);
    put_f32(p + 20, pr->pitch);
}

static void pack_decision(const ng_decision_t *d, uint8_t *p)
{
    p[0] = d->state;
    p[1] = d->action;
    put_u16(p + 2, d->reason);
    put_f32(p + 4, d->vx);
    put_f32(p + 8, d->vy);
    put_f32(p + 12, d->vz);
    put_f32(p + 16, d->yaw_rate);
    put_u32(p + 20, d->loop_seq);
}

int ng_decode(const uint8_t *buf, size_t len, ng_header_t *h,
              const uint8_t **payload)
{
    size_t plen;
    size_t total;
    uint32_t want_crc;
    uint32_t got_crc;

    if (buf == NULL || h == NULL || payload == NULL)
        return NG_E_LEN;

    if (len < (size_t)NG_HEADER_SIZE)
        return NG_E_SHORT;

    h->magic = get_u16(buf + 0);
    h->version = buf[2];
    h->msg_type = buf[3];
    h->seq = get_u32(buf + 4);
    h->t_us = get_u64(buf + 8);
    h->payload_len = get_u16(buf + 16);
    h->reserved = get_u16(buf + 18);

    if (h->magic != NG_MAGIC)
        return NG_E_MAGIC;
    if (h->version != NG_PROTO_VERSION)
        return NG_E_VERSION;

    plen = payload_size_for(h->msg_type);
    if (plen == 0u) {
        /* STATUS and FAULT carry a variable payload, bounded by the buffer. */
        if (h->msg_type != (uint8_t)NG_MSG_STATUS &&
            h->msg_type != (uint8_t)NG_MSG_FAULT)
            return NG_E_TYPE;
        if (h->payload_len > NG_MAX_PAYLOAD)
            return NG_E_LEN;
        plen = h->payload_len;
    }

    if (h->payload_len != plen)
        return NG_E_LEN;

    total = (size_t)NG_HEADER_SIZE + plen + (size_t)NG_CRC_SIZE;
    if (len != total)
        return NG_E_LEN;

    want_crc = get_u32(buf + NG_HEADER_SIZE + plen);
    got_crc = ng_crc32(buf, (size_t)NG_HEADER_SIZE + plen);
    if (want_crc != got_crc)
        return NG_E_CRC;

    *payload = buf + NG_HEADER_SIZE;
    return NG_OK;
}

int ng_decode_telemetry(const uint8_t *payload, size_t n, ng_telemetry_t *out)
{
    if (payload == NULL || out == NULL)
        return NG_E_LEN;
    if (n != (size_t)NG_TELEMETRY_PAYLOAD)
        return NG_E_LEN;

    out->pos_n = get_f32(payload + 0);
    out->pos_e = get_f32(payload + 4);
    out->pos_d = get_f32(payload + 8);
    out->vel_n = get_f32(payload + 12);
    out->vel_e = get_f32(payload + 16);
    out->vel_d = get_f32(payload + 20);
    out->alt_m = get_f32(payload + 24);
    out->gps_quality = payload[28];
    out->nav_confidence = payload[29];
    out->estimator_health = payload[30];
    out->flight_mode = payload[31];
    out->status_flags = get_u32(payload + 32);
    return NG_OK;
}

int ng_decode_proposal(const uint8_t *payload, size_t n, ng_proposal_t *out)
{
    if (payload == NULL || out == NULL)
        return NG_E_LEN;
    if (n != (size_t)NG_PROPOSAL_PAYLOAD)
        return NG_E_LEN;

    out->vx = get_f32(payload + 0);
    out->vy = get_f32(payload + 4);
    out->vz = get_f32(payload + 8);
    out->yaw_rate = get_f32(payload + 12);
    out->roll = get_f32(payload + 16);
    out->pitch = get_f32(payload + 20);
    return NG_OK;
}

size_t ng_encode(uint8_t msg_type, uint32_t seq, uint64_t t_us,
                 const void *payload_struct, uint8_t *buf, size_t cap)
{
    size_t plen;
    size_t total;

    if (payload_struct == NULL || buf == NULL)
        return 0u;

    plen = payload_size_for(msg_type);
    if (plen == 0u)
        return 0u;

    total = (size_t)NG_HEADER_SIZE + plen + (size_t)NG_CRC_SIZE;
    if (cap < total)
        return 0u;

    put_u16(buf + 0, NG_MAGIC);
    buf[2] = (uint8_t)NG_PROTO_VERSION;
    buf[3] = msg_type;
    put_u32(buf + 4, seq);
    put_u64(buf + 8, t_us);
    put_u16(buf + 16, (uint16_t)plen);
    put_u16(buf + 18, 0u);

    switch (msg_type) {
    case (uint8_t)NG_MSG_TELEMETRY:
        pack_telemetry((const ng_telemetry_t *)payload_struct, buf + 20);
        break;
    case (uint8_t)NG_MSG_PROPOSAL:
        pack_proposal((const ng_proposal_t *)payload_struct, buf + 20);
        break;
    case (uint8_t)NG_MSG_DECISION:
        pack_decision((const ng_decision_t *)payload_struct, buf + 20);
        break;
    default:
        return 0u;
    }

    put_u32(buf + NG_HEADER_SIZE + plen,
            ng_crc32(buf, (size_t)NG_HEADER_SIZE + plen));
    return total;
}

size_t ng_encode_status(uint32_t seq, uint64_t t_us, const char *text,
                        uint8_t *buf, size_t cap)
{
    size_t plen;
    size_t total;

    if (text == NULL || buf == NULL)
        return 0u;

    plen = strlen(text);
    if (plen > (size_t)NG_MAX_PAYLOAD)
        plen = (size_t)NG_MAX_PAYLOAD;

    total = (size_t)NG_HEADER_SIZE + plen + (size_t)NG_CRC_SIZE;
    if (cap < total)
        return 0u;

    put_u16(buf + 0, NG_MAGIC);
    buf[2] = (uint8_t)NG_PROTO_VERSION;
    buf[3] = (uint8_t)NG_MSG_STATUS;
    put_u32(buf + 4, seq);
    put_u64(buf + 8, t_us);
    put_u16(buf + 16, (uint16_t)plen);
    put_u16(buf + 18, 0u);

    if (plen > 0u)
        memcpy(buf + NG_HEADER_SIZE, text, plen);

    put_u32(buf + NG_HEADER_SIZE + plen,
            ng_crc32(buf, (size_t)NG_HEADER_SIZE + plen));
    return total;
}
