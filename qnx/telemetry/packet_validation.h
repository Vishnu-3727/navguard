#ifndef NG_PACKET_VALIDATION_H
#define NG_PACKET_VALIDATION_H

/*
 * Telemetry packet validation: sequence tracking and field range checks.
 *
 * Kept free of OS calls so it is shared by the QNX telemetry ingress process
 * and the host unit tests. Operates only on already-decoded messages; framing
 * and CRC are the codec's job (ng_protocol.h).
 */

#include <stdint.h>

#include "ng_protocol.h"

/* Per-sender sequence state. last_t_us is maintained by the caller that owns
 * the receiver clock offset estimate; ng_seq_check does not touch it. */
typedef struct {
    uint32_t last_seq;
    int      have_last;
    uint64_t last_t_us;
} ng_seq_tracker_t;

enum ng_seq_result {
    NG_SEQ_OK        = 0,
    NG_SEQ_DUPLICATE = 1,
    NG_SEQ_OLD       = 2,
    NG_SEQ_STALE     = 3
};

/*
 * Update the tracker with an arriving sequence number.
 * Uses RFC 1982 serial-number arithmetic: 0xFFFFFFFF -> 0 is newer.
 * Returns NG_SEQ_OK for a newer packet (and advances the tracker),
 * NG_SEQ_DUPLICATE for the same number as last time, NG_SEQ_OLD for an
 * older one. Rejected packets never advance the tracker.
 */
int ng_seq_check(ng_seq_tracker_t *t, uint32_t seq);

/*
 * Check the sender timestamp against the last accepted packet.
 * Returns NG_SEQ_STALE when the tracker has a last packet and its last_t_us is
 * more than NG_STALE_SENDER_US behind t_us (exactly 500 ms is still fresh).
 * Returns NG_SEQ_OK otherwise, including when t_us is newer (a packet never
 * goes stale by moving forward) and when the tracker is empty.
 *
 * The tracker is read-only here: on NG_SEQ_OK the caller records the accepted
 * packet with ng_seq_check and stores its t_us in t->last_t_us.
 */
int ng_freshness_check(const ng_seq_tracker_t *t, uint64_t t_us);

/*
 * Check telemetry field ranges.
 * Returns NG_OK, NG_E_NONFINITE when any float field is NaN or +/-Inf, or
 * NG_E_RANGE when a field is outside its documented range.
 *
 * Ranges: |pos| <= 10000 m, |vel| <= 100 m/s, alt -100..5000 m,
 * gps_quality and nav_confidence <= 100, estimator_health <= 2,
 * flight_mode <= 5.
 */
int ng_telemetry_ranges_ok(const ng_telemetry_t *t);

#endif /* NG_PACKET_VALIDATION_H */
