#ifndef NG_DEVCTL_H
#define NG_DEVCTL_H

/*
 * Devctl interface shared between safety_rm and ngctl (plus telemetry/supervisor
 * processes). Structs use fixed-width fields only and compile on both the host
 * and QNX; QNX devctl command codes are guarded by __QNX__.
 */

#include <stdint.h>

#ifdef __QNX__
#include <devctl.h>
#endif

#include "ng_protocol.h"
#include "state_machine.h"

#define NG_RM_PATH "/dev/navguard/control"

#define NG_RM_FAULT_RING_LEN 16u

typedef struct {
    uint8_t  state;
    uint8_t  fallback;
    uint8_t  worker_alive;
    uint8_t  restarts;
    uint8_t  gps_quality;
    uint8_t  nav_confidence;
    uint8_t  estimator_health;
    uint8_t  reserved;
    uint64_t telem_age_ns;    /* UINT64_MAX when never received */
    uint64_t hb_age_ns;       /* UINT64_MAX when never received */
    uint64_t proposal_age_ns; /* UINT64_MAX when never received */
    uint32_t loop_seq;
    uint32_t proposals_accepted;
    uint32_t proposals_rejected;
    uint32_t telem_accepted;
    uint32_t transitions;
} ng_rm_status_t;

typedef struct {
    ng_telemetry_t telem;
} ng_rm_telem_t;

typedef struct {
    uint8_t alive;
    uint8_t restarts_in_window;
} ng_rm_worker_t;

typedef struct {
    uint32_t        count;
    ng_transition_t last[NG_RM_FAULT_RING_LEN]; /* newest last; array capped at 16 */
} ng_rm_faults_t;

typedef struct {
    uint64_t ticks;
    uint64_t misses;
    uint64_t last_exec_ns;
    uint64_t max_exec_ns;
    uint64_t last_period_ns;
    uint64_t min_period_ns;
    uint64_t max_period_ns;
    uint64_t max_lateness_ns;
    uint32_t p50_exec_ns;
    uint32_t p99_exec_ns;
} ng_rm_timing_t;

typedef struct {
    uint32_t ipv4_be;
    uint16_t port_be;
    uint16_t pad;
} ng_rm_peer_t;

typedef struct {
    uint32_t rx_ok;
    uint32_t dup_rej;
    uint32_t old_rej;
    uint32_t stale_rej;
    uint32_t crc_rej;
    uint32_t bad_rej;
    uint32_t range_rej;
    uint32_t fault_rx;
} ng_rm_rxstats_t;

#ifdef __QNX__
#define NG_DCMD_GET_STATUS     __DIOF(_DCMD_MISC, 0x40, ng_rm_status_t)
#define NG_DCMD_GET_DECISION   __DIOF(_DCMD_MISC, 0x41, ng_decision_t)
#define NG_DCMD_GET_FAULTS     __DIOF(_DCMD_MISC, 0x42, ng_rm_faults_t)
#define NG_DCMD_GET_TIMING     __DIOF(_DCMD_MISC, 0x43, ng_rm_timing_t)
#define NG_DCMD_SET_TELEMETRY  __DIOT(_DCMD_MISC, 0x44, ng_rm_telem_t)
#define NG_DCMD_HEARTBEAT      __DION(_DCMD_MISC, 0x45)
#define NG_DCMD_SET_WORKER     __DIOT(_DCMD_MISC, 0x46, ng_rm_worker_t)
#define NG_DCMD_OPERATOR_RESET __DION(_DCMD_MISC, 0x47)
#define NG_DCMD_SET_PEER       __DIOT(_DCMD_MISC, 0x48, ng_rm_peer_t)
#define NG_DCMD_SET_RX_STATS   __DIOT(_DCMD_MISC, 0x49, ng_rm_rxstats_t)
#endif

#endif /* NG_DEVCTL_H */
