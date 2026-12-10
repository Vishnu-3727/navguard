#ifndef NG_PROTOCOL_H
#define NG_PROTOCOL_H

/*
 * NavGuard wire protocol, version 1.
 *
 * Frame: 20-byte header || payload || u32 crc32 (IEEE, same as zlib.crc32),
 * all integers and floats in network byte order (big-endian). Floats are
 * IEEE-754 binary32, sent as their 32-bit pattern.
 *
 * Nothing in this file makes OS calls: the codec is portable C11 and is
 * compiled unchanged for the QNX target and the host unit tests.
 */

#include <stddef.h>
#include <stdint.h>

#define NG_MAGIC          0x4E47u /* "NG" */
#define NG_PROTO_VERSION  1u
#define NG_HEADER_SIZE    20u
#define NG_CRC_SIZE       4u
#define NG_MAX_PAYLOAD    1024u

/* Fixed payload sizes for the messages the codec encodes/decodes. */
#define NG_TELEMETRY_PAYLOAD 36u
#define NG_PROPOSAL_PAYLOAD  24u
#define NG_DECISION_PAYLOAD  24u

enum ng_msg_type {
    NG_MSG_TELEMETRY = 1,
    NG_MSG_PROPOSAL  = 2,
    NG_MSG_DECISION  = 3,
    NG_MSG_STATUS    = 4,
    NG_MSG_FAULT     = 5
};

#define NG_FAULT_ID_RM_CRASH 11u
#define NG_FAULT_ID_EST_STARTUP_HANG 12u
#define NG_FAULT_ID_RM_STALL 13u

/* Wire header layout (offset: field)
 *   0  magic        u16
 *   2  version      u8
 *   3  msg_type     u8
 *   4  seq          u32
 *   8  t_us         u64  (sender monotonic microseconds)
 *  16  payload_len  u16
 *  18  reserved     u16  (must be zero; ignored on receive)
 */
typedef struct {
    uint16_t magic;
    uint8_t  version;
    uint8_t  msg_type;
    uint32_t seq;
    uint64_t t_us;
    uint16_t payload_len;
    uint16_t reserved;
} ng_header_t;

/* Telemetry payload, 36 bytes.
 * estimator_health: 0 OK, 1 DEGRADED, 2 FAILED
 * flight_mode:      0 GROUND, 1 TAKEOFF, 2 MISSION, 3 HOLD, 4 LAND, 5 RTL
 */
typedef struct {
    float    pos_n;
    float    pos_e;
    float    pos_d;
    float    vel_n;
    float    vel_e;
    float    vel_d;
    float    alt_m;
    uint8_t  gps_quality;
    uint8_t  nav_confidence;
    uint8_t  estimator_health;
    uint8_t  flight_mode;
    uint32_t status_flags;
} ng_telemetry_t;

/* Proposal payload, 24 bytes. vx/vy/vz in m/s, yaw_rate in rad/s,
 * roll/pitch in rad (body-frame rates and attitudes proposed by nav). */
typedef struct {
    float vx;
    float vy;
    float vz;
    float yaw_rate;
    float roll;
    float pitch;
} ng_proposal_t;

/* Decision payload, 24 bytes. */
typedef struct {
    uint8_t  state;
    uint8_t  action;
    uint16_t reason;
    float    vx;
    float    vy;
    float    vz;
    float    yaw_rate;
    uint32_t loop_seq;
} ng_decision_t;

enum ng_err {
    NG_OK           = 0,
    NG_E_SHORT      = -1,
    NG_E_MAGIC      = -2,
    NG_E_VERSION    = -3,
    NG_E_TYPE       = -4,
    NG_E_LEN        = -5,
    NG_E_CRC        = -6,
    NG_E_RANGE      = -7,
    NG_E_NONFINITE  = -8
};

/* CRC-32/IEEE (reflected 0xEDB88320, init/xorout 0xFFFFFFFF). */
uint32_t ng_crc32(const uint8_t *p, size_t n);

/*
 * Decode and structurally validate a complete frame.
 * Returns NG_OK, or a negative ng_err. On success *h describes the header and
 * *payload points into buf at the first payload byte.
 */
int ng_decode(const uint8_t *buf, size_t len, ng_header_t *h,
              const uint8_t **payload);

int ng_decode_telemetry(const uint8_t *payload, size_t n, ng_telemetry_t *out);
int ng_decode_proposal(const uint8_t *payload, size_t n, ng_proposal_t *out);

/*
 * Encode a frame of the given type. payload_struct must point at the matching
 * struct (ng_telemetry_t / ng_proposal_t / ng_decision_t). Returns bytes
 * written, or 0 when cap is too small or the type is not encodable.
 */
size_t ng_encode(uint8_t msg_type, uint32_t seq, uint64_t t_us,
                 const void *payload_struct, uint8_t *buf, size_t cap);

/*
 * Encode an NG_MSG_STATUS frame from a NUL-terminated text string.
 * Payload is the text bytes without NUL, length capped at NG_MAX_PAYLOAD.
 * Returns total bytes written, or 0 when text/buf is NULL or cap is too small.
 */
size_t ng_encode_status(uint32_t seq, uint64_t t_us, const char *text,
                        uint8_t *buf, size_t cap);

#endif /* NG_PROTOCOL_H */
