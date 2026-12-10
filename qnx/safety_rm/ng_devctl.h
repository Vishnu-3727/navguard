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
    int32_t  pid;             /* safety_rm pid, for supervisor adoption */
} ng_rm_status_t;

typedef struct {
    ng_telemetry_t telem;
} ng_rm_telem_t;

typedef struct {
    ng_telemetry_t telem;
    uint64_t       age_ns; /* UINT64_MAX when never received */
    uint8_t        valid;  /* 0 before any telemetry, 1 otherwise */
} ng_rm_telem_age_t;

typedef struct {
    uint8_t alive;
    uint8_t restarts_in_window;
    uint8_t pad[2];
    int32_t worker_pid;
} ng_rm_worker_t;

typedef struct {
    ng_transition_t tr;
    int64_t         telem_age_us; /* -1 when never received */
    int64_t         hb_age_us;    /* -1 when never received */
    int64_t         prop_age_us;  /* -1 when never received */
} ng_rm_fault_entry_t;

typedef struct {
    uint32_t            count;
    ng_rm_fault_entry_t last[NG_RM_FAULT_RING_LEN]; /* newest last; array capped at 16 */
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
    uint64_t window_ticks;
} ng_rm_timing_t;

typedef struct {
    uint32_t ipv4_be;
    uint16_t port_be;
    uint16_t pad;
} ng_rm_peer_t;

#define NG_FAULT_ID_NONE           0u
#define NG_FAULT_ID_EST_FREEZE     1u
#define NG_FAULT_ID_EST_CRASH      2u
#define NG_FAULT_ID_EST_NAN        3u
#define NG_FAULT_ID_EST_INF        4u
#define NG_FAULT_ID_EST_EXTREME    5u
#define NG_FAULT_ID_WORKER_RESTART 6u
#define NG_FAULT_ID_CPU_STRESS_ON  7u
#define NG_FAULT_ID_CPU_STRESS_OFF 8u
#define NG_FAULT_ID_OPERATOR_RESET 9u
#define NG_FAULT_ID_TIMING_RESET   10u

typedef struct {
    uint32_t rx_ok;
    uint32_t dup_rej;
    uint32_t old_rej;
    uint32_t stale_rej;
    uint32_t crc_rej;
    uint32_t bad_rej;
    uint32_t range_rej;
    uint32_t fault_rx;
    int32_t  last_err;
    uint8_t  last_fault_id;
    uint8_t  pad[3];
    uint64_t last_fault_t_us;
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
#define NG_DCMD_GET_TELEMETRY  __DIOF(_DCMD_MISC, 0x4A, ng_rm_telem_age_t)
#define NG_DCMD_RESET_TIMING   __DION(_DCMD_MISC, 0x4B)
#endif

#endif /* NG_DEVCTL_H */
