#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 Safety Resource Manager & Real-Time Safety Loop.
 *
 * Exposes NG_RM_PATH (/dev/navguard/control) via dispatch_create/resmgr_attach,
 * runs the 10 ms SCHED_FIFO safety loop on an independent thread with seqlock
 * input/output slots (no mutexes, no I/O, no allocation in the loop), and
 * publishes UDP decisions/status + slog2 transition logs on a normal-priority
 * sender thread.
 */

#include <arpa/inet.h>
#include <errno.h>
#include <math.h>
#include <netinet/in.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/iofunc.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/resmgr.h>
#include <sys/slog2.h>
#include <sys/socket.h>
#include <sys/syspage.h>
#include <time.h>
#include <unistd.h>

#include "ng_config.h"
#include "ng_devctl.h"
#include "ng_protocol.h"
#include "ng_safety_types.h"
#include "ng_seqlock.h"
#include "safety_tick.h"
#include "state_machine.h"

#define NG_SENDER_PRIO 25

/* --- Shared seqlock slots --- */

typedef struct {
    ng_seqlock_t   lock;
    uint8_t        has_telem;
    uint64_t       rx_ns;
    ng_telemetry_t telem;
    uint32_t       count;
} telem_slot_t;

typedef struct {
    ng_seqlock_t lock;
    uint64_t     hb_ns;
} hb_slot_t;

typedef struct {
    ng_seqlock_t lock;
    uint8_t      alive;
    uint8_t      restarts_in_window;
    int32_t      worker_pid;
} worker_slot_t;

typedef struct {
    ng_seqlock_t  lock;
    uint8_t       has_proposal;
    uint64_t      rx_ns;
    uint32_t      write_seq;
    ng_proposal_t proposal;
} proposal_slot_t;

typedef struct {
    ng_seqlock_t    lock;
    ng_decision_t   decision;
    ng_sm_t         sm;
    ng_timing_t     timing;
    ng_rm_faults_t  faults;
    uint64_t        telem_rx_ns;
    uint64_t        hb_rx_ns;
    uint64_t        proposal_rx_ns;
    uint8_t         has_telem;
    uint8_t         has_proposal;
    uint8_t         gps_quality;
    uint8_t         nav_confidence;
    uint8_t         estimator_health;
    uint8_t         worker_alive;
    uint8_t         restarts;
    uint32_t        proposals_accepted;
    uint32_t        proposals_rejected;
    uint32_t        telem_accepted;
} output_slot_t;

typedef struct {
    ng_seqlock_t lock;
    uint8_t      has_peer;
    ng_rm_peer_t peer;
} peer_slot_t;

typedef struct {
    ng_seqlock_t    lock;
    ng_rm_rxstats_t stats;
} rxstats_slot_t;

_Static_assert(sizeof(telem_slot_t) % 4u == 0u, "telem_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(hb_slot_t) % 4u == 0u, "hb_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(worker_slot_t) % 4u == 0u, "worker_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(proposal_slot_t) % 4u == 0u, "proposal_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(output_slot_t) % 4u == 0u, "output_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(peer_slot_t) % 4u == 0u, "peer_slot_t payload must be multiple of 4 bytes");
_Static_assert(sizeof(rxstats_slot_t) % 4u == 0u, "rxstats_slot_t payload must be multiple of 4 bytes");

static telem_slot_t    g_telem_slot;
static hb_slot_t       g_hb_slot;
static worker_slot_t   g_worker_slot;
static proposal_slot_t g_prop_slot;
static output_slot_t   g_out_slot;
static peer_slot_t     g_peer_slot;
static rxstats_slot_t  g_rxstats_slot;

#define NG_DEC_RING_LEN 16u

typedef struct {
    ng_decision_t    entries[NG_DEC_RING_LEN];
    _Atomic uint32_t head;  /* written by safety_loop_thread */
    _Atomic uint32_t tail;  /* written by sender_thread */
    _Atomic uint64_t drops;
} dec_ring_t;

static dec_ring_t g_dec_ring;

static atomic_int      g_stop = 0;
static atomic_int      g_reset_req = 0;
static atomic_int      g_reset_result = -1;
static atomic_int      g_timing_reset_req = 0;
static atomic_int      g_loop_prio = 0;
static atomic_int      g_loop_cpu = -1;
static atomic_uint     g_udp_errors = 0;

static slog2_buffer_t  g_slog = NULL;
static ng_action_t     g_fallback = NG_ACT_HOLD;
static int             g_prio = 50;
static int             g_cpu_auto = 1;
static int             g_cpu_opt = -1;
static gid_t           g_gid = (gid_t)NG_EST_DEFAULT_GID;
static int             g_udp_fd = -1;
static struct sockaddr_in g_udp_dst;
static int             g_udp_enabled = 0;
static int             g_udp_fixed = 0;

/* --- Helpers --- */

static uint64_t monotonic_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static struct timespec ns_to_ts(uint64_t ns)
{
    struct timespec ts;
    ts.tv_sec = (time_t)(ns / 1000000000ull);
    ts.tv_nsec = (long)(ns % 1000000000ull);
    return ts;
}

static const char *state_name(uint8_t s)
{
    switch (s) {
    case NG_ST_INIT:     return "INIT";
    case NG_ST_NORMAL:   return "NORMAL";
    case NG_ST_DEGRADED: return "DEGRADED";
    case NG_ST_FAILSAFE: return "FAILSAFE";
    case NG_ST_LOCKOUT:  return "RECOVERY_LOCKOUT";
    default:             return "UNKNOWN";
    }
}

static const char *action_name(uint8_t a)
{
    switch (a) {
    case NG_ACT_PASS:   return "PASS";
    case NG_ACT_CLAMP:  return "CLAMP";
    case NG_ACT_HOLD:   return "HOLD";
    case NG_ACT_LAND:   return "LAND";
    case NG_ACT_RTL:    return "RTL";
    case NG_ACT_DISARM: return "DISARM";
    default:            return "UNKNOWN";
    }
}

static const char *reason_name(uint16_t r)
{
    switch (r) {
    case NG_R_NONE:           return "NONE";
    case NG_R_NONFINITE:      return "NONFINITE";
    case NG_R_STATE:          return "STATE";
    case NG_R_STALE_PROPOSAL: return "STALE_PROPOSAL";
    case NG_R_SPEED:          return "SPEED";
    case NG_R_ATTITUDE:       return "ATTITUDE";
    case NG_R_YAW:            return "YAW";
    case NG_R_TELEM_STALE:    return "TELEM_STALE";
    case NG_R_HB_STALE:       return "HB_STALE";
    case NG_R_GPS:            return "GPS";
    case NG_R_CONF:           return "CONF";
    case NG_R_EST_FAILED:     return "EST_FAILED";
    case NG_R_WORKER_CRASH:   return "WORKER_CRASH";
    case NG_R_LOCKOUT:        return "LOCKOUT";
    case NG_R_OPERATOR:       return "OPERATOR";
    case NG_R_GEOFENCE:       return "GEOFENCE";
    default:                  return "UNKNOWN";
    }
}

static int read_output_snapshot(output_slot_t *snap)
{
    output_slot_t tmp;
    if (ng_seq_read(&g_out_slot.lock, &tmp, &g_out_slot, sizeof tmp)) {
        *snap = tmp;
        return 1;
    }
    return 0;
}

static void fill_status_struct(const output_slot_t *out, uint64_t now_ns,
                               ng_rm_status_t *st)
{
    memset(st, 0, sizeof *st);
    st->state = (uint8_t)out->sm.state;
    st->fallback = (uint8_t)out->sm.fallback;
    st->worker_alive = out->worker_alive;
    st->restarts = out->restarts;
    st->gps_quality = out->gps_quality;
    st->nav_confidence = out->nav_confidence;
    st->estimator_health = out->estimator_health;
    st->telem_age_ns = out->has_telem
        ? ((now_ns >= out->telem_rx_ns) ? (now_ns - out->telem_rx_ns) : 0u)
        : UINT64_MAX;
    st->hb_age_ns = (out->hb_rx_ns != 0u)
        ? ((now_ns >= out->hb_rx_ns) ? (now_ns - out->hb_rx_ns) : 0u)
        : UINT64_MAX;
    st->proposal_age_ns = out->has_proposal
        ? ((now_ns >= out->proposal_rx_ns) ? (now_ns - out->proposal_rx_ns) : 0u)
        : UINT64_MAX;
    st->loop_seq = out->decision.loop_seq;
    st->proposals_accepted = out->proposals_accepted;
    st->proposals_rejected = out->proposals_rejected;
    st->telem_accepted = out->telem_accepted;
    st->transitions = out->faults.count;
    st->pid = (int32_t)getpid();
}

static void sort_u32(uint32_t *a, size_t n);
static void fill_timing_struct(const ng_timing_t *src, ng_rm_timing_t *dst);

static int format_status_line(char *buf, size_t cap, const output_slot_t *out,
                              uint64_t now_ns)
{
    ng_rm_status_t st;
    unsigned long long telem_age_ms;
    unsigned long long hb_age_ms;
    unsigned long long prop_age_ms;
    unsigned long hold_ms;
    unsigned long max_exec_us;
    unsigned long long max_exec_ns;
    unsigned long long min_per_us;
    unsigned long long max_per_us;
    unsigned long long max_late_us;
    unsigned long p99_exec_us;
    unsigned long p99_exec_ns;
    unsigned long long window_ticks;
    unsigned long long t_us;
    ng_rm_timing_t tm;

    fill_status_struct(out, now_ns, &st);
    telem_age_ms = (st.telem_age_ns == UINT64_MAX)
        ? 1000000ull
        : (unsigned long long)(st.telem_age_ns / 1000000ull);
    hb_age_ms = (st.hb_age_ns == UINT64_MAX)
        ? 1000000ull
        : (unsigned long long)(st.hb_age_ns / 1000000ull);
    prop_age_ms = (st.proposal_age_ns == UINT64_MAX)
        ? 1000000ull
        : (unsigned long long)(st.proposal_age_ns / 1000000ull);

    if (out->sm.state == NG_ST_NORMAL) {
        hold_ms = 1000ul;
    } else if (out->sm.healthy) {
        uint64_t elapsed_ms = (now_ns > out->sm.healthy_since_ns)
            ? ((now_ns - out->sm.healthy_since_ns) / 1000000ull)
            : 0ull;
        hold_ms = (elapsed_ms < 1000ull) ? (unsigned long)elapsed_ms : 1000ul;
    } else {
        hold_ms = 0ul;
    }

    max_exec_us = (unsigned long)(out->timing.max_exec_ns / 1000ull);
    max_exec_ns = (unsigned long long)out->timing.max_exec_ns;
    min_per_us = (unsigned long long)(out->timing.min_period_ns / 1000ull);
    max_per_us = (unsigned long long)(out->timing.max_period_ns / 1000ull);
    max_late_us = (unsigned long long)(out->timing.max_lateness_ns / 1000ull);
    fill_timing_struct(&out->timing, &tm);
    p99_exec_us = (unsigned long)(tm.p99_exec_ns / 1000u);
    p99_exec_ns = (unsigned long)tm.p99_exec_ns;
    window_ticks = (unsigned long long)tm.window_ticks;
    t_us = (unsigned long long)(now_ns / 1000ull);

    rxstats_slot_t rx;
    memset(&rx, 0, sizeof rx);
    if (!ng_seq_read(&g_rxstats_slot.lock, &rx, &g_rxstats_slot, sizeof rx))
        memset(&rx, 0, sizeof rx);

    unsigned long long ring_drops =
        (unsigned long long)atomic_load_explicit(&g_dec_ring.drops, memory_order_relaxed);
    int loop_prio = atomic_load_explicit(&g_loop_prio, memory_order_acquire);
    int loop_cpu = atomic_load_explicit(&g_loop_cpu, memory_order_acquire);

    int n = snprintf(buf, cap,
        "target=qnx state=%s gps=%u conf=%u est=%u worker_alive=%u restarts=%u "
        "telem_age_ms=%llu hb_age_ms=%llu hold_ms=%lu prop_age_ms=%llu "
        "loop_seq=%u prop_ok=%u prop_rej=%u telem_rx=%u "
        "rx_ok=%u dup_rej=%u old_rej=%u stale_rej=%u crc_rej=%u range_rej=%u "
        "bad_rej=%u rej_last=%d fault_rx=%u "
        "transitions=%u misses=%llu window_ticks=%llu ring_drops=%llu "
        "max_exec_us=%lu max_exec_ns=%llu t_us=%llu "
        "min_per_us=%llu max_per_us=%llu max_late_us=%llu "
        "p99_exec_us=%lu p99_exec_ns=%lu "
        "fault_t_us=%llu fault_id=%u "
        "late_hist=%llu,%llu,%llu,%llu,%llu,%llu "
        "loop_prio=%d loop_policy=FIFO cpu=%d\n",
        state_name(st.state),
        (unsigned)st.gps_quality, (unsigned)st.nav_confidence,
        (unsigned)st.estimator_health, st.worker_alive ? 1u : 0u,
        (unsigned)st.restarts,
        telem_age_ms, hb_age_ms, hold_ms, prop_age_ms,
        (unsigned)st.loop_seq,
        (unsigned)st.proposals_accepted, (unsigned)st.proposals_rejected,
        (unsigned)st.telem_accepted,
        (unsigned)rx.stats.rx_ok, (unsigned)rx.stats.dup_rej,
        (unsigned)rx.stats.old_rej, (unsigned)rx.stats.stale_rej,
        (unsigned)rx.stats.crc_rej, (unsigned)rx.stats.range_rej,
        (unsigned)rx.stats.bad_rej, (int)rx.stats.last_err,
        (unsigned)rx.stats.fault_rx,
        (unsigned)st.transitions,
        (unsigned long long)out->timing.misses, window_ticks, ring_drops,
        max_exec_us, max_exec_ns, t_us,
        min_per_us, max_per_us, max_late_us,
        p99_exec_us, p99_exec_ns,
        (unsigned long long)rx.stats.last_fault_t_us,
        (unsigned)rx.stats.last_fault_id,
        (unsigned long long)out->timing.late_hist[0],
        (unsigned long long)out->timing.late_hist[1],
        (unsigned long long)out->timing.late_hist[2],
        (unsigned long long)out->timing.late_hist[3],
        (unsigned long long)out->timing.late_hist[4],
        (unsigned long long)out->timing.late_hist[5],
        loop_prio, loop_cpu);
    if (n < 0)
        return 0;
    if ((size_t)n >= cap)
        return (int)(cap - 1u);
    return n;
}

static void sort_u32(uint32_t *a, size_t n)
{
    for (size_t i = 1u; i < n; i++) {
        uint32_t key = a[i];
        size_t j = i;
        while (j > 0u && a[j - 1u] > key) {
            a[j] = a[j - 1u];
            j--;
        }
        a[j] = key;
    }
}

static void fill_timing_struct(const ng_timing_t *src, ng_rm_timing_t *dst)
{
    uint32_t tmp[NG_TIMING_RING_LEN];
    size_t n;

    memset(dst, 0, sizeof *dst);
    dst->ticks = src->ticks;
    dst->misses = src->misses;
    dst->last_exec_ns = src->last_exec_ns;
    dst->max_exec_ns = src->max_exec_ns;
    dst->last_period_ns = src->last_period_ns;
    dst->min_period_ns = src->min_period_ns;
    dst->max_period_ns = src->max_period_ns;
    dst->max_lateness_ns = src->max_lateness_ns;
    dst->window_ticks = src->window_ticks;

    n = (src->ticks < NG_TIMING_RING_LEN)
            ? (size_t)src->ticks
            : (size_t)NG_TIMING_RING_LEN;
    if (n == 0u)
        return;

    memcpy(tmp, src->ring, n * sizeof(uint32_t));
    sort_u32(tmp, n);
    dst->p50_exec_ns = tmp[(n * 50u) / 100u];
    dst->p99_exec_ns = tmp[(n * 99u) / 100u];
}

static void record_fault_transition(ng_rm_faults_t *f, const ng_transition_t *tr,
                                    int64_t telem_age_us, int64_t hb_age_us,
                                    int64_t prop_age_us)
{
    ng_rm_fault_entry_t entry;
    entry.tr = *tr;
    entry.telem_age_us = telem_age_us;
    entry.hb_age_us = hb_age_us;
    entry.prop_age_us = prop_age_us;

    if (f->count < NG_RM_FAULT_RING_LEN) {
        f->last[f->count] = entry;
    } else {
        memmove(&f->last[0], &f->last[1],
                (NG_RM_FAULT_RING_LEN - 1u) * sizeof(ng_rm_fault_entry_t));
        f->last[NG_RM_FAULT_RING_LEN - 1u] = entry;
    }
    f->count++;
}

/* --- Resource Manager I/O Handlers --- */

/* Extended OCB: keeps the formatted status line with the open, so a read
 * that is split across chunks returns the rest of the same snapshot. */
typedef struct {
    iofunc_ocb_t hdr;                     /* must stay first */
    int          status_len;
    char         status_buf[NG_MAX_PAYLOAD];
} rm_ocb_t;

static IOFUNC_OCB_T *rm_ocb_calloc(resmgr_context_t *ctp, IOFUNC_ATTR_T *attr)
{
    (void)ctp;
    (void)attr;
    return (IOFUNC_OCB_T *)calloc(1, sizeof(rm_ocb_t));
}

static void rm_ocb_free(IOFUNC_OCB_T *ocb)
{
    free(ocb);
}

static iofunc_funcs_t g_ocb_funcs = {
    .nfuncs = _IOFUNC_NFUNCS,
    .ocb_calloc = rm_ocb_calloc,
    .ocb_free = rm_ocb_free
};

static iofunc_mount_t g_mountpoint;

static int io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    rm_ocb_t *ro = (rm_ocb_t *)ocb;
    iofunc_ocb_t *o = (iofunc_ocb_t *)ocb;
    int nonblock = 0;
    int status = iofunc_read_verify(ctp, msg, o, &nonblock);
    if (status != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;

    if (o->offset == 0) {
        output_slot_t snap;
        memset(&snap, 0, sizeof snap);
        if (!read_output_snapshot(&snap))
            return EAGAIN;
        ro->status_len = format_status_line(ro->status_buf,
                                            sizeof ro->status_buf,
                                            &snap, monotonic_ns());
    }

    int nbytes = ro->status_len;
    if (o->offset >= (off_t)nbytes) {
        MsgReply(ctp->rcvid, 0, NULL, 0);
        return _RESMGR_NOREPLY;
    }

    size_t avail = (size_t)nbytes - (size_t)o->offset;
    size_t n = (msg->i.nbytes < avail) ? msg->i.nbytes : avail;
    MsgReply(ctp->rcvid, (long)n, ro->status_buf + o->offset, n);
    o->offset += (off_t)n;
    return _RESMGR_NOREPLY;
}

static int io_write(resmgr_context_t *ctp, io_write_t *msg, RESMGR_OCB_T *ocb)
{
    iofunc_ocb_t *o = (iofunc_ocb_t *)ocb;
    int nonblock = 0;
    int status = iofunc_write_verify(ctp, msg, o, &nonblock);
    if (status != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;
    if (msg->i.nbytes != sizeof(ng_proposal_t))
        return EINVAL;

    ng_proposal_t prop;
    ssize_t nread = resmgr_msgread(ctp, &prop, sizeof prop, sizeof msg->i);
    if (nread < 0)
        return errno;
    if (nread != (ssize_t)sizeof prop)
        return EINVAL;

    uint64_t rx_ns = monotonic_ns();
    static uint32_t prop_write_seq = 0u; /* single writer (devctl thread) */
    prop_write_seq++;
    ng_seq_write(&g_prop_slot.lock, &g_prop_slot,
                 &(proposal_slot_t){ .has_proposal = 1u, .rx_ns = rx_ns,
                                     .write_seq = prop_write_seq, .proposal = prop },
                 sizeof(proposal_slot_t));

    _IO_SET_WRITE_NBYTES(ctp, sizeof prop);
    return EOK;
}

static int require_root_devctl(resmgr_context_t *ctp, const char *cmd_name,
                               atomic_int *warned_flag)
{
    struct _client_info info;
    memset(&info, 0, sizeof info);
    if (ConnectClientInfo(ctp->info.scoid, &info, 0) != 0) {
        if (g_slog != NULL && atomic_exchange(warned_flag, 1) == 0) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "devctl(%s) rejected: ConnectClientInfo failed: %s",
                   cmd_name, strerror(errno));
        }
        return EPERM;
    }
    if (info.cred.euid != 0) {
        if (g_slog != NULL && atomic_exchange(warned_flag, 1) == 0) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "devctl(%s) rejected: EPERM for pid=%d euid=%u",
                   cmd_name, (int)info.pid, (unsigned)info.cred.euid);
        }
        return EPERM;
    }
    return EOK;
}

static int io_devctl(resmgr_context_t *ctp, io_devctl_t *msg, RESMGR_OCB_T *ocb)
{
    static atomic_int warned_set_telem = 0;
    static atomic_int warned_heartbeat = 0;
    static atomic_int warned_set_worker = 0;
    static atomic_int warned_set_peer = 0;
    static atomic_int warned_set_rxstats = 0;
    static atomic_int warned_op_reset = 0;
    static atomic_int warned_reset_timing = 0;

    iofunc_ocb_t *o = (iofunc_ocb_t *)ocb;
    int status = iofunc_devctl_default(ctp, msg, o);
    if (status != _RESMGR_DEFAULT)
        return status;

    void *data = _DEVCTL_DATA(msg->i);
    output_slot_t snap;
    memset(&snap, 0, sizeof snap);

    switch (msg->i.dcmd) {
    case NG_DCMD_GET_STATUS: {
        if (msg->i.nbytes < sizeof(ng_rm_status_t))
            return EINVAL;
        if (!read_output_snapshot(&snap))
            return EAGAIN;
        ng_rm_status_t st;
        fill_status_struct(&snap, monotonic_ns(), &st);
        memcpy(data, &st, sizeof st);
        memset(&msg->o, 0, sizeof msg->o);
        msg->o.ret_val = EOK;
        msg->o.nbytes = (int32_t)sizeof st;
        SETIOV(ctp->iov, &msg->o, sizeof msg->o + sizeof st);
        return _RESMGR_NPARTS(1);
    }

    case NG_DCMD_GET_DECISION: {
        if (msg->i.nbytes < sizeof(ng_decision_t))
            return EINVAL;
        if (!read_output_snapshot(&snap))
            return EAGAIN;
        memcpy(data, &snap.decision, sizeof snap.decision);
        memset(&msg->o, 0, sizeof msg->o);
        msg->o.ret_val = EOK;
        msg->o.nbytes = (int32_t)sizeof snap.decision;
        SETIOV(ctp->iov, &msg->o, sizeof msg->o + sizeof snap.decision);
        return _RESMGR_NPARTS(1);
    }

    case NG_DCMD_GET_FAULTS: {
        if (msg->i.nbytes < sizeof(ng_rm_faults_t))
            return EINVAL;
        if (!read_output_snapshot(&snap))
            return EAGAIN;
        memcpy(data, &snap.faults, sizeof snap.faults);
        memset(&msg->o, 0, sizeof msg->o);
        msg->o.ret_val = EOK;
        msg->o.nbytes = (int32_t)sizeof snap.faults;
        SETIOV(ctp->iov, &msg->o, sizeof msg->o + sizeof snap.faults);
        return _RESMGR_NPARTS(1);
    }

    case NG_DCMD_GET_TIMING: {
        if (msg->i.nbytes < sizeof(ng_rm_timing_t))
            return EINVAL;
        if (!read_output_snapshot(&snap))
            return EAGAIN;
        ng_rm_timing_t tm;
        fill_timing_struct(&snap.timing, &tm);
        memcpy(data, &tm, sizeof tm);
        memset(&msg->o, 0, sizeof msg->o);
        msg->o.ret_val = EOK;
        msg->o.nbytes = (int32_t)sizeof tm;
        SETIOV(ctp->iov, &msg->o, sizeof msg->o + sizeof tm);
        return _RESMGR_NPARTS(1);
    }

    case NG_DCMD_GET_TELEMETRY: {
        if (msg->i.nbytes < sizeof(ng_rm_telem_age_t))
            return EINVAL;
        telem_slot_t ts;
        if (!ng_seq_read(&g_telem_slot.lock, &ts, &g_telem_slot, sizeof ts))
            return EAGAIN;
        ng_rm_telem_age_t ta;
        memset(&ta, 0, sizeof ta);
        if (ts.has_telem) {
            uint64_t now_ns = monotonic_ns();
            ta.telem = ts.telem;
            ta.age_ns = (now_ns >= ts.rx_ns) ? (now_ns - ts.rx_ns) : 0u;
            ta.valid = 1u;
        } else {
            ta.age_ns = UINT64_MAX;
            ta.valid = 0u;
        }
        memcpy(data, &ta, sizeof ta);
        memset(&msg->o, 0, sizeof msg->o);
        msg->o.ret_val = EOK;
        msg->o.nbytes = (int32_t)sizeof ta;
        SETIOV(ctp->iov, &msg->o, sizeof msg->o + sizeof ta);
        return _RESMGR_NPARTS(1);
    }

    case NG_DCMD_SET_TELEMETRY: {
        int auth = require_root_devctl(ctp, "SET_TELEMETRY", &warned_set_telem);
        if (auth != EOK)
            return auth;
        if (msg->i.nbytes != sizeof(ng_rm_telem_t))
            return EINVAL;
        ng_rm_telem_t t;
        memcpy(&t, data, sizeof t);
        if (t.telem.gps_quality > NG_QUALITY_MAX ||
            t.telem.nav_confidence > NG_QUALITY_MAX ||
            t.telem.estimator_health > NG_ESTIMATOR_FAILED ||
            t.telem.flight_mode > NG_FLIGHT_MODE_MAX) {
            return EINVAL;
        }
        uint64_t rx_ns = monotonic_ns();
        static uint32_t telem_count = 0u; /* single writer (devctl thread) */
        telem_count++;
        ng_seq_write(&g_telem_slot.lock, &g_telem_slot,
                     &(telem_slot_t){ .has_telem = 1u, .rx_ns = rx_ns,
                                      .telem = t.telem, .count = telem_count },
                     sizeof(telem_slot_t));
        return EOK;
    }

    case NG_DCMD_HEARTBEAT: {
        worker_slot_t w;
        if (!ng_seq_read(&g_worker_slot.lock, &w, &g_worker_slot, sizeof w))
            return EAGAIN;

        struct _client_info info;
        memset(&info, 0, sizeof info);
        if (ConnectClientInfo(ctp->info.scoid, &info, 0) != 0) {
            if (g_slog != NULL && atomic_exchange(&warned_heartbeat, 1) == 0) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "devctl(HEARTBEAT) rejected: ConnectClientInfo failed: %s",
                       strerror(errno));
            }
            return EPERM;
        }

        int authorized = (w.worker_pid == 0)
            ? (info.cred.euid == 0)
            : (info.pid > 0 && (int64_t)info.pid == (int64_t)w.worker_pid);
        if (!authorized) {
            if (g_slog != NULL && atomic_exchange(&warned_heartbeat, 1) == 0) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "devctl(HEARTBEAT) rejected: EPERM for pid=%d euid=%u (worker_pid=%d)",
                       (int)info.pid, (unsigned)info.cred.euid, (int)w.worker_pid);
            }
            return EPERM;
        }

        uint64_t rx_ns = monotonic_ns();
        ng_seq_write(&g_hb_slot.lock, &g_hb_slot,
                     &(hb_slot_t){ .hb_ns = rx_ns }, sizeof(hb_slot_t));
        return EOK;
    }

    case NG_DCMD_SET_WORKER: {
        int auth = require_root_devctl(ctp, "SET_WORKER", &warned_set_worker);
        if (auth != EOK)
            return auth;
        if (msg->i.nbytes != sizeof(ng_rm_worker_t))
            return EINVAL;
        ng_rm_worker_t w;
        memcpy(&w, data, sizeof w);
        ng_seq_write(&g_worker_slot.lock, &g_worker_slot,
                     &(worker_slot_t){ .alive = w.alive,
                                       .restarts_in_window = w.restarts_in_window,
                                       .worker_pid = w.worker_pid },
                     sizeof(worker_slot_t));
        return EOK;
    }

    case NG_DCMD_SET_PEER: {
        int auth = require_root_devctl(ctp, "SET_PEER", &warned_set_peer);
        if (auth != EOK)
            return auth;
        if (msg->i.nbytes != sizeof(ng_rm_peer_t))
            return EINVAL;
        ng_rm_peer_t p;
        memcpy(&p, data, sizeof p);
        ng_seq_write(&g_peer_slot.lock, &g_peer_slot,
                     &(peer_slot_t){ .has_peer = 1u, .peer = p },
                     sizeof(peer_slot_t));
        return EOK;
    }

    case NG_DCMD_SET_RX_STATS: {
        int auth = require_root_devctl(ctp, "SET_RX_STATS", &warned_set_rxstats);
        if (auth != EOK)
            return auth;
        if (msg->i.nbytes != sizeof(ng_rm_rxstats_t))
            return EINVAL;
        ng_rm_rxstats_t rs;
        memcpy(&rs, data, sizeof rs);
        ng_seq_write(&g_rxstats_slot.lock, &g_rxstats_slot,
                     &(rxstats_slot_t){ .stats = rs }, sizeof(rxstats_slot_t));
        return EOK;
    }

    case NG_DCMD_OPERATOR_RESET: {
        int auth = require_root_devctl(ctp, "OPERATOR_RESET", &warned_op_reset);
        if (auth != EOK)
            return auth;
        atomic_store(&g_reset_result, -1);
        atomic_store(&g_reset_req, 1);
        struct timespec step = { 0, 1000000L }; /* 1 ms */
        int res = -1;
        for (int i = 0; i < 50; i++) {
            res = atomic_load(&g_reset_result);
            if (res != -1)
                break;
            nanosleep(&step, NULL);
        }
        if (res == 1)
            return EOK;
        if (res == 2)
            return EALREADY;
        atomic_store(&g_reset_req, 0);
        return EAGAIN;
    }

    case NG_DCMD_RESET_TIMING: {
        int auth = require_root_devctl(ctp, "RESET_TIMING", &warned_reset_timing);
        if (auth != EOK)
            return auth;
        atomic_store(&g_timing_reset_req, 1);
        return EOK;
    }

    default:
        return ENOSYS;
    }
}

static void hr_timer_fail(timer_t *timer, int *hr_ok, const char *op, int err)
{
    fprintf(stderr, "safety_loop: %s failed: %s\n", op, strerror(err));
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "safety_loop: high-resolution timer failed: %s; falling back to clock_nanosleep",
               strerror(err));
    }
    timer_delete(*timer);
    *hr_ok = 0;
}

/* --- Safety Loop Thread (SCHED_FIFO) --- */

static void *safety_loop_thread(void *arg)
{
    (void)arg;

    {
        int pol = 0;
        struct sched_param sp;
        memset(&sp, 0, sizeof sp);
        if (pthread_getschedparam(pthread_self(), &pol, &sp) == 0)
            atomic_store_explicit(&g_loop_prio, sp.sched_priority, memory_order_release);
        else
            atomic_store_explicit(&g_loop_prio, g_prio, memory_order_release);
    }

    {
        int num_cpu = (_syspage_ptr != NULL) ? (int)_syspage_ptr->num_cpu : 0;
        int target_cpu = g_cpu_auto ? (num_cpu - 1) : g_cpu_opt;

        if (!g_cpu_auto && g_cpu_opt == -1) {
            atomic_store_explicit(&g_loop_cpu, -1, memory_order_release);
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_INFO,
                       "safety_loop cpu pinning disabled (-c -1, num_cpu=%d)",
                       num_cpu);
            }
        } else if (target_cpu < 0 || (num_cpu > 0 && target_cpu >= num_cpu) ||
                   target_cpu >= (int)(sizeof(unsigned) * 8u)) {
            atomic_store_explicit(&g_loop_cpu, -1, memory_order_release);
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "safety_loop cpu pinning skipped: invalid cpu=%d (num_cpu=%d); running unpinned",
                       target_cpu, num_cpu);
            }
        } else {
            unsigned runmask = 1u << (unsigned)target_cpu;
            if (ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET, &runmask) == -1) {
                int err = errno;
                atomic_store_explicit(&g_loop_cpu, -1, memory_order_release);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET, cpu=%d) failed: %s; running unpinned",
                           target_cpu, strerror(err));
                }
            } else {
                atomic_store_explicit(&g_loop_cpu, target_cpu, memory_order_release);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_INFO,
                           "safety_loop pinned to cpu=%d (num_cpu=%d, prev_mask=0x%x)",
                           target_cpu, num_cpu, runmask);
                }
            }
        }
    }

    ng_sm_t sm;
    ng_sm_init(&sm, g_fallback);

    ng_timing_t timing;
    ng_timing_init(&timing);

    ng_rm_faults_t faults;
    memset(&faults, 0, sizeof faults);

    telem_slot_t cur_telem;
    hb_slot_t cur_hb;
    worker_slot_t cur_worker;
    proposal_slot_t cur_prop;
    memset(&cur_telem, 0, sizeof cur_telem);
    memset(&cur_hb, 0, sizeof cur_hb);
    memset(&cur_worker, 0, sizeof cur_worker);
    memset(&cur_prop, 0, sizeof cur_prop);
    cur_worker.alive = 0u;

    uint32_t loop_seq = 0u;
    uint32_t last_prop_write_seq = 0u;
    uint32_t proposals_accepted = 0u;
    uint32_t proposals_rejected = 0u;
    int      has_prev_dec = 0;
    uint8_t  prev_state = 0u;
    uint8_t  prev_action = 0u;
    uint16_t prev_reason = 0u;

    /* QNX 8 fires normal timers on the 1 ms tick; a timer whose tolerance is
     * set below the tick (TIMER_TOLERANCE) is high-resolution (needs
     * PROCMGR_AID_HIGH_RESOLUTION_TIMER, allowed for root by default). We wait
     * on its signal so releases are not tick-aligned. */
    sigset_t hr_set;
    sigemptyset(&hr_set);
    sigaddset(&hr_set, SIGRTMIN);
    (void)pthread_sigmask(SIG_BLOCK, &hr_set, NULL);
    timer_t hr_timer;
    int hr_ok = 0;
    {
        struct sigevent ev;
        SIGEV_SIGNAL_THREAD_INIT(&ev, SIGRTMIN, 0, 0);
        if (timer_create(CLOCK_MONOTONIC, &ev, &hr_timer) == 0) {
            struct itimerspec tol;
            memset(&tol, 0, sizeof tol);
            tol.it_value.tv_nsec = 1000;
            if (timer_settime(hr_timer, TIMER_TOLERANCE, &tol, NULL) == 0)
                hr_ok = 1;
            else {
                fprintf(stderr, "warning: timer tolerance failed: %s\n", strerror(errno));
                timer_delete(hr_timer);
            }
        } else {
            fprintf(stderr, "warning: timer_create failed: %s\n", strerror(errno));
        }
    }
    if (!hr_ok && g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "safety_loop: high-resolution timer unavailable; falling back to clock_nanosleep");
    }
    uint64_t next_ns = monotonic_ns() + NG_LOOP_PERIOD_NS;
    uint64_t prev_start_ns = 0u;

    while (!atomic_load(&g_stop)) {
        struct timespec req = ns_to_ts(next_ns);
        int rc;
        if (hr_ok) {
            struct itimerspec its;
            memset(&its, 0, sizeof its);
            its.it_value = req;
            rc = timer_settime(hr_timer, TIMER_ABSTIME, &its, NULL);
            if (rc != 0) {
                hr_timer_fail(&hr_timer, &hr_ok, "timer_settime", errno);
                continue;
            }
            if (sigwaitinfo(&hr_set, NULL) == -1) {
                int sw_err = errno;
                if (sw_err == EINTR)
                    continue;
                hr_timer_fail(&hr_timer, &hr_ok, "sigwaitinfo", sw_err);
                continue;
            }
            rc = 0;
        } else {
            rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &req, NULL);
        }
        if (rc == EINTR)
            continue;

        uint64_t start_ns = monotonic_ns();
        uint64_t lateness_ns = (start_ns > next_ns) ? (start_ns - next_ns) : 0u;
        uint64_t period_ns = (prev_start_ns == 0u) ? 0u : (start_ns - prev_start_ns);
        prev_start_ns = start_ns;

        if (atomic_exchange(&g_timing_reset_req, 0) == 1)
            ng_timing_init(&timing);

        /* Read input slots; keep previous copy if seqlock read gives up. */
        telem_slot_t tmp_t;
        if (ng_seq_read(&g_telem_slot.lock, &tmp_t, &g_telem_slot, sizeof tmp_t))
            cur_telem = tmp_t;

        hb_slot_t tmp_h;
        if (ng_seq_read(&g_hb_slot.lock, &tmp_h, &g_hb_slot, sizeof tmp_h))
            cur_hb = tmp_h;

        worker_slot_t tmp_w;
        if (ng_seq_read(&g_worker_slot.lock, &tmp_w, &g_worker_slot, sizeof tmp_w))
            cur_worker = tmp_w;

        proposal_slot_t tmp_p;
        if (ng_seq_read(&g_prop_slot.lock, &tmp_p, &g_prop_slot, sizeof tmp_p))
            cur_prop = tmp_p;

        int64_t telem_age_us = cur_telem.has_telem
            ? (int64_t)(((start_ns >= cur_telem.rx_ns) ? (start_ns - cur_telem.rx_ns) : 0u) / 1000ull)
            : -1;
        int64_t hb_age_us = (cur_hb.hb_ns != 0u)
            ? (int64_t)(((start_ns >= cur_hb.hb_ns) ? (start_ns - cur_hb.hb_ns) : 0u) / 1000ull)
            : -1;
        int64_t prop_age_us = cur_prop.has_proposal
            ? (int64_t)(((start_ns >= cur_prop.rx_ns) ? (start_ns - cur_prop.rx_ns) : 0u) / 1000ull)
            : -1;

        /* Handle pending operator reset at the start of the tick. */
        if (atomic_exchange(&g_reset_req, 0) == 1) {
            if (sm.state != NG_ST_LOCKOUT) {
                atomic_store(&g_reset_result, 2);
            } else {
                ng_health_t h;
                h.telem_age_ns = cur_telem.has_telem
                    ? ((start_ns >= cur_telem.rx_ns) ? (start_ns - cur_telem.rx_ns) : 0u)
                    : UINT64_MAX;
                h.hb_age_ns = (cur_hb.hb_ns == 0u)
                    ? UINT64_MAX
                    : ((start_ns >= cur_hb.hb_ns) ? (start_ns - cur_hb.hb_ns) : 0u);
                h.gps_quality = cur_telem.telem.gps_quality;
                h.nav_confidence = cur_telem.telem.nav_confidence;
                h.estimator_health = cur_telem.telem.estimator_health;
                h.worker_alive = cur_worker.alive;
                h.restarts_in_window = cur_worker.restarts_in_window;
                h.fence_dist_m = sqrtf(cur_telem.telem.pos_n * cur_telem.telem.pos_n +
                                       cur_telem.telem.pos_e * cur_telem.telem.pos_e);
                h.alt_m = cur_telem.telem.alt_m;

                ng_transition_t reset_tr;
                int ok = ng_sm_operator_reset(&sm, &h, start_ns, &reset_tr);
                if (ok)
                    record_fault_transition(&faults, &reset_tr,
                                            telem_age_us, hb_age_us, prop_age_us);
                atomic_store(&g_reset_result, ok ? 1 : 0);
            }
        }

        ng_tick_in_t in;
        in.has_telem = cur_telem.has_telem;
        in.telem_rx_ns = cur_telem.rx_ns;
        in.gps_quality = cur_telem.telem.gps_quality;
        in.nav_confidence = cur_telem.telem.nav_confidence;
        in.estimator_health = cur_telem.telem.estimator_health;
        in.hb_ns = cur_hb.hb_ns;
        in.worker_alive = cur_worker.alive;
        in.restarts_in_window = cur_worker.restarts_in_window;
        in.has_proposal = cur_prop.has_proposal;
        in.proposal_rx_ns = cur_prop.rx_ns;
        in.proposal = cur_prop.proposal;
        in.fence_dist_m = sqrtf(cur_telem.telem.pos_n * cur_telem.telem.pos_n +
                                cur_telem.telem.pos_e * cur_telem.telem.pos_e);
        in.alt_m = cur_telem.telem.alt_m;

        loop_seq++;
        ng_decision_t dec;
        ng_transition_t tr;
        if (ng_safety_tick(&sm, &in, start_ns, loop_seq, &dec, &tr))
            record_fault_transition(&faults, &tr,
                                    telem_age_us, hb_age_us, prop_age_us);

        if (!has_prev_dec || dec.state != prev_state ||
            dec.action != prev_action || dec.reason != prev_reason) {
            has_prev_dec = 1;
            prev_state = dec.state;
            prev_action = dec.action;
            prev_reason = dec.reason;

            uint32_t h = atomic_load_explicit(&g_dec_ring.head, memory_order_relaxed);
            uint32_t t = atomic_load_explicit(&g_dec_ring.tail, memory_order_acquire);
            if ((uint32_t)(h - t) >= NG_DEC_RING_LEN) {
                atomic_fetch_add_explicit(&g_dec_ring.drops, 1ull, memory_order_relaxed);
            } else {
                g_dec_ring.entries[h & (NG_DEC_RING_LEN - 1u)] = dec;
                atomic_store_explicit(&g_dec_ring.head, h + 1u, memory_order_release);
            }
        }

        if (cur_prop.has_proposal && cur_prop.write_seq != last_prop_write_seq) {
            last_prop_write_seq = cur_prop.write_seq;
            if (dec.action == (uint8_t)NG_ACT_PASS ||
                dec.action == (uint8_t)NG_ACT_CLAMP) {
                proposals_accepted++;
            } else {
                proposals_rejected++;
            }
        }

        uint64_t end_ns = monotonic_ns();
        uint64_t exec_ns = (end_ns > start_ns) ? (end_ns - start_ns) : 0u;
        ng_timing_record(&timing, period_ns, lateness_ns, exec_ns);

        ng_seq_write(&g_out_slot.lock, &g_out_slot,
                     &(output_slot_t){
                         .decision = dec,
                         .sm = sm,
                         .timing = timing,
                         .faults = faults,
                         .telem_rx_ns = cur_telem.rx_ns,
                         .hb_rx_ns = cur_hb.hb_ns,
                         .proposal_rx_ns = cur_prop.rx_ns,
                         .has_telem = cur_telem.has_telem,
                         .has_proposal = cur_prop.has_proposal,
                         .gps_quality = cur_telem.telem.gps_quality,
                         .nav_confidence = cur_telem.telem.nav_confidence,
                         .estimator_health = cur_telem.telem.estimator_health,
                         .worker_alive = cur_worker.alive,
                         .restarts = cur_worker.restarts_in_window,
                         .proposals_accepted = proposals_accepted,
                         .proposals_rejected = proposals_rejected,
                         .telem_accepted = cur_telem.count,
                     },
                     sizeof(output_slot_t));

        next_ns += NG_LOOP_PERIOD_NS;
        if (end_ns > next_ns) {
            uint64_t behind = end_ns - next_ns;
            uint64_t skips = (behind / NG_LOOP_PERIOD_NS) + 1u;
            int already_missed = (lateness_ns > NG_LOOP_PERIOD_NS ||
                                  exec_ns > NG_LOOP_PERIOD_NS - lateness_ns);
            timing.misses += already_missed ? (skips - 1u) : skips;
            next_ns += skips * NG_LOOP_PERIOD_NS;
        }
    }

    if (hr_ok)
        timer_delete(hr_timer);

    return NULL;
}

/* --- Normal-Priority Sender & Logger Thread --- */

static void send_udp_frame(const uint8_t *buf, size_t len)
{
    if (!g_udp_enabled || g_udp_fd < 0 || len == 0u)
        return;
    ssize_t sent = sendto(g_udp_fd, buf, len, 0,
                          (const struct sockaddr *)&g_udp_dst,
                          sizeof g_udp_dst);
    if (sent < 0)
        atomic_fetch_add(&g_udp_errors, 1u);
}

static void *sender_thread(void *arg)
{
    (void)arg;

    uint32_t last_dec_seq = 0u;
    uint32_t udp_dec_seq = 0u;
    uint32_t udp_status_seq = 0u;
    uint32_t logged_faults = 0u;
    unsigned tick_20ms = 0u;

    struct timespec interval = { 0, 20000000L }; /* 20 ms */
    output_slot_t snap;
    memset(&snap, 0, sizeof snap);

    while (!atomic_load(&g_stop)) {
        nanosleep(&interval, NULL);
        tick_20ms++;

        if (!g_udp_fixed) {
            peer_slot_t ps;
            if (ng_seq_read(&g_peer_slot.lock, &ps, &g_peer_slot, sizeof ps) &&
                ps.has_peer) {
                memset(&g_udp_dst, 0, sizeof g_udp_dst);
                g_udp_dst.sin_family = AF_INET;
                g_udp_dst.sin_addr.s_addr = ps.peer.ipv4_be;
                g_udp_dst.sin_port = ps.peer.port_be;
                g_udp_enabled = 1;
            }
        }

        if (!read_output_snapshot(&snap))
            continue;

        uint64_t now_ns = monotonic_ns();
        uint64_t t_us = now_ns / 1000ull;

        /* Log any new state transitions to slog2 and stdout, and emit event=transition STATUS frames. */
        if (snap.faults.count > logged_faults) {
            uint32_t total = snap.faults.count;
            uint32_t avail = (total < NG_RM_FAULT_RING_LEN) ? total : NG_RM_FAULT_RING_LEN;
            uint32_t missed = (total - logged_faults);
            if (missed > NG_RM_FAULT_RING_LEN) {
                uint32_t gap = missed - NG_RM_FAULT_RING_LEN;
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "transition ring gap: %u transitions dropped before send",
                           (unsigned)gap);
                }
                printf("transition ring gap: %u transitions dropped before send\n",
                       (unsigned)gap);
            }
            uint32_t start = (missed < avail) ? (avail - missed) : 0u;
            for (uint32_t i = start; i < avail; i++) {
                const ng_rm_fault_entry_t *fe = &snap.faults.last[i];
                const ng_transition_t *tr = &fe->tr;
                uint32_t tr_n = total - (avail - 1u - i);
                unsigned long long tr_t_us = (unsigned long long)(tr->t_ns / 1000ull);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_NOTICE,
                           "transition %s -> %s reason=%s t_ns=%llu",
                           state_name((uint8_t)tr->from),
                           state_name((uint8_t)tr->to),
                           reason_name((uint16_t)tr->reason),
                           (unsigned long long)tr->t_ns);
                }
                printf("transition %s -> %s reason=%s t_ns=%llu\n",
                       state_name((uint8_t)tr->from),
                       state_name((uint8_t)tr->to),
                       reason_name((uint16_t)tr->reason),
                       (unsigned long long)tr->t_ns);

                char tr_text[320];
                int tr_len = snprintf(tr_text, sizeof tr_text,
                    "event=transition n=%u from=%s to=%s reason=%s t_us=%llu "
                    "telem_age_us=%lld hb_age_us=%lld prop_age_us=%lld",
                    (unsigned)tr_n,
                    state_name((uint8_t)tr->from),
                    state_name((uint8_t)tr->to),
                    reason_name((uint16_t)tr->reason),
                    tr_t_us,
                    (long long)fe->telem_age_us,
                    (long long)fe->hb_age_us,
                    (long long)fe->prop_age_us);
                if (tr_len > 0) {
                    uint8_t frame[512];
                    size_t flen = ng_encode_status(++udp_status_seq, t_us, tr_text,
                                                   frame, sizeof frame);
                    send_udp_frame(frame, flen);
                }
            }
            fflush(stdout);
            logged_faults = total;
        }

        /* First drain every unsent decision-event ring entry in order. */
        uint32_t rt = atomic_load_explicit(&g_dec_ring.tail, memory_order_relaxed);
        uint32_t rh = atomic_load_explicit(&g_dec_ring.head, memory_order_acquire);
        while (rt != rh) {
            ng_decision_t ev = g_dec_ring.entries[rt & (NG_DEC_RING_LEN - 1u)];
            rt++;
            atomic_store_explicit(&g_dec_ring.tail, rt, memory_order_release);

            uint8_t frame[128];
            size_t flen = ng_encode((uint8_t)NG_MSG_DECISION, ++udp_dec_seq,
                                    t_us, &ev, frame, sizeof frame);
            send_udp_frame(frame, flen);
            last_dec_seq = ev.loop_seq;
        }

        if (snap.decision.loop_seq != last_dec_seq &&
            (int32_t)(snap.decision.loop_seq - last_dec_seq) > 0) {
            uint8_t frame[128];
            size_t flen = ng_encode((uint8_t)NG_MSG_DECISION, ++udp_dec_seq,
                                    t_us, &snap.decision, frame, sizeof frame);
            send_udp_frame(frame, flen);
            last_dec_seq = snap.decision.loop_seq;
        }

        if ((tick_20ms % 5u) == 0u) {
            char text[NG_MAX_PAYLOAD];
            int tlen = format_status_line(text, sizeof text, &snap, now_ns);
            if (tlen > 0) {
                uint8_t frame[1060];
                size_t flen = ng_encode_status(++udp_status_seq, t_us, text,
                                               frame, sizeof frame);
                send_udp_frame(frame, flen);
            }
        }
    }

    return NULL;
}

/* --- Signal Handling & CLI --- */

static void on_signal(int sig)
{
    (void)sig;
    atomic_store(&g_stop, 1);
}

static int parse_fallback(const char *s, ng_action_t *out)
{
    if (strcmp(s, "hold") == 0) {
        *out = NG_ACT_HOLD;
        return 0;
    }
    if (strcmp(s, "land") == 0) {
        *out = NG_ACT_LAND;
        return 0;
    }
    if (strcmp(s, "rtl") == 0) {
        *out = NG_ACT_RTL;
        return 0;
    }
    return -1;
}

static void init_slog2(void)
{
    slog2_buffer_set_config_t cfg;
    memset(&cfg, 0, sizeof cfg);
    cfg.buffer_set_name = "navguard_safety_rm";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "safety";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) != 0)
        g_slog = NULL;
}

static void usage(const char *prog)
{
    fprintf(stderr, "usage: %s [-p prio] [-H host] [-P port] [-f hold|land|rtl] [-g gid] [-c cpu]\n",
            prog);
}

int main(int argc, char **argv)
{
    const char *host = NULL;
    uint16_t port = 47911u;
    int opt;

    while ((opt = getopt(argc, argv, "p:H:P:f:g:c:")) != -1) {
        switch (opt) {
        case 'p':
            g_prio = atoi(optarg);
            if (g_prio < 1 || g_prio > 255) {
                fprintf(stderr, "invalid priority: %s\n", optarg);
                return 1;
            }
            break;
        case 'H':
            host = optarg;
            break;
        case 'P': {
            long p = strtol(optarg, NULL, 10);
            if (p <= 0 || p > 65535) {
                fprintf(stderr, "invalid port: %s\n", optarg);
                return 1;
            }
            port = (uint16_t)p;
            break;
        }
        case 'f':
            if (parse_fallback(optarg, &g_fallback) != 0) {
                fprintf(stderr, "invalid fallback: %s\n", optarg);
                return 1;
            }
            break;
        case 'g': {
            char *end = NULL;
            errno = 0;
            long v = strtol(optarg, &end, 10);
            if (errno != 0 || end == optarg || *end != '\0' || v < 0) {
                fprintf(stderr, "invalid gid: %s\n", optarg);
                return 1;
            }
            g_gid = (gid_t)v;
            break;
        }
        case 'c': {
            char *end = NULL;
            errno = 0;
            long v = strtol(optarg, &end, 10);
            if (errno != 0 || end == optarg || *end != '\0' || v < -1 || v > 1024) {
                fprintf(stderr, "invalid cpu: %s\n", optarg);
                return 1;
            }
            g_cpu_opt = (int)v;
            g_cpu_auto = 0;
            break;
        }
    default:
            usage(argv[0]);
            return 1;
        }
    }

    init_slog2();

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    if (sigaction(SIGTERM, &sa, NULL) != 0) {
        int err = errno;
        perror("sigaction");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "sigaction(SIGTERM) failed: %s", strerror(err));
        return 1;
    }
    if (sigaction(SIGINT, &sa, NULL) != 0) {
        int err = errno;
        perror("sigaction");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "sigaction(SIGINT) failed: %s", strerror(err));
        return 1;
    }

    g_udp_fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (g_udp_fd < 0) {
        perror("socket");
        return 1;
    }
    if (host != NULL) {
        memset(&g_udp_dst, 0, sizeof g_udp_dst);
        g_udp_dst.sin_family = AF_INET;
        g_udp_dst.sin_port = htons(port);
        if (inet_pton(AF_INET, host, &g_udp_dst.sin_addr) != 1) {
            fprintf(stderr, "invalid IPv4 host: %s\n", host);
            close(g_udp_fd);
            return 1;
        }
        g_udp_fixed = 1;
        g_udp_enabled = 1;
    }

    /* Initialise seqlock slots (worker starts not alive until supervisor reports it). */
    ng_seq_init(&g_telem_slot.lock);
    ng_seq_init(&g_hb_slot.lock);
    ng_seq_init(&g_worker_slot.lock);
    ng_seq_init(&g_prop_slot.lock);
    ng_seq_init(&g_out_slot.lock);
    ng_seq_init(&g_peer_slot.lock);
    ng_seq_init(&g_rxstats_slot.lock);
    g_worker_slot.alive = 0u;
    g_worker_slot.restarts_in_window = 0u;
    g_worker_slot.worker_pid = 0;
    atomic_init(&g_dec_ring.head, 0u);
    atomic_init(&g_dec_ring.tail, 0u);
    atomic_init(&g_dec_ring.drops, 0u);

    if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
        fprintf(stderr, "warning: mlockall failed: %s\n", strerror(errno));
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_WARNING, "mlockall failed: %s", strerror(errno));
    }

    dispatch_t *dpp = dispatch_create();
    if (dpp == NULL) {
        perror("dispatch_create");
        return 1;
    }

    resmgr_attr_t rattr;
    memset(&rattr, 0, sizeof rattr);
    rattr.nparts_max = 1;
    rattr.msg_max_size = 2048;

    resmgr_connect_funcs_t cfuncs;
    resmgr_io_funcs_t ifuncs;
    iofunc_attr_t attr;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cfuncs,
                     _RESMGR_IO_NFUNCS, &ifuncs);
    ifuncs.read = io_read;
    ifuncs.write = io_write;
    ifuncs.devctl = io_devctl;
    iofunc_attr_init(&attr, S_IFNAM | 0660, NULL, NULL);
    iofunc_mount_init(&g_mountpoint, sizeof g_mountpoint);
    g_mountpoint.funcs = &g_ocb_funcs;
    attr.mount = &g_mountpoint;
    /*
     * Set group to the worker gid (default NG_EST_DEFAULT_GID) while keeping
     * mode 0660 so the unprivileged worker group can open/reopen the node.
     * Writes remain restricted: SET_*, OPERATOR_RESET, and RESET_TIMING
     * already require euid 0 (require_root_devctl).
     */
    attr.gid = g_gid;

    int rm_id = resmgr_attach(dpp, &rattr, NG_RM_PATH, _FTYPE_ANY, 0,
                              &cfuncs, &ifuncs, &attr);
    if (rm_id == -1) {
        perror("resmgr_attach");
        dispatch_destroy(dpp);
        return 1;
    }

    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    if (ctp == NULL) {
        perror("dispatch_context_alloc");
        resmgr_detach(dpp, rm_id, _RESMGR_DETACH_ALL);
        dispatch_destroy(dpp);
        return 1;
    }

    /* Block SIGINT/SIGTERM before the loop and sender threads exist so the
     * signals are delivered to this dispatch thread and interrupt it. */
    sigset_t blk;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    int smrc = pthread_sigmask(SIG_BLOCK, &blk, NULL);
    if (smrc != 0) {
        fprintf(stderr, "pthread_sigmask(SIG_BLOCK): %s\n", strerror(smrc));
        return 1;
    }

    pthread_attr_t lattr;
    struct sched_param sp;
    pthread_attr_init(&lattr);
    pthread_attr_setinheritsched(&lattr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&lattr, SCHED_FIFO);
    memset(&sp, 0, sizeof sp);
    sp.sched_priority = g_prio;
    pthread_attr_setschedparam(&lattr, &sp);

    pthread_t loop_tid;
    int prc = pthread_create(&loop_tid, &lattr, safety_loop_thread, NULL);
    pthread_attr_destroy(&lattr);
    if (prc != 0) {
        fprintf(stderr, "pthread_create(safety_loop): %s\n", strerror(prc));
        resmgr_detach(dpp, rm_id, _RESMGR_DETACH_ALL);
        dispatch_context_free(ctp);
        dispatch_destroy(dpp);
        return 1;
    }

    pthread_t send_tid;
    {
        pthread_attr_t sattr;
        struct sched_param ssp;

        pthread_attr_init(&sattr);
        pthread_attr_setinheritsched(&sattr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&sattr, SCHED_FIFO);
        memset(&ssp, 0, sizeof ssp);
        ssp.sched_priority = NG_SENDER_PRIO;
        pthread_attr_setschedparam(&sattr, &ssp);

        prc = pthread_create(&send_tid, &sattr, sender_thread, NULL);
        if (prc != 0) {
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "pthread_create(sender prio=%d policy=FIFO): %s; falling back to default",
                       NG_SENDER_PRIO, strerror(prc));
            }
            fprintf(stderr,
                    "warning: pthread_create(sender prio=%d): %s; falling back to default\n",
                    NG_SENDER_PRIO, strerror(prc));
            prc = pthread_create(&send_tid, NULL, sender_thread, NULL);
        } else {
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_INFO,
                       "sender thread started prio=%d policy=FIFO",
                       NG_SENDER_PRIO);
            }
        }
        pthread_attr_destroy(&sattr);
    }
    if (prc != 0) {
        fprintf(stderr, "pthread_create(sender): %s\n", strerror(prc));
        atomic_store(&g_stop, 1);
        pthread_join(loop_tid, NULL);
        resmgr_detach(dpp, rm_id, _RESMGR_DETACH_ALL);
        dispatch_context_free(ctp);
        dispatch_destroy(dpp);
        return 1;
    }

    int exit_code = 0;
    smrc = pthread_sigmask(SIG_UNBLOCK, &blk, NULL);
    if (smrc != 0) {
        fprintf(stderr, "pthread_sigmask(SIG_UNBLOCK): %s\n", strerror(smrc));
        /* Skip the dispatch loop; the shutdown path below still joins both threads. */
        atomic_store(&g_stop, 1);
        exit_code = 1;
    }

    if (g_udp_fixed) {
        printf("safety_rm: path=%s prio=%d fallback=%s udp=%s:%u\n",
               NG_RM_PATH, g_prio, action_name((uint8_t)g_fallback), host, (unsigned)port);
    } else {
        printf("safety_rm: path=%s prio=%d fallback=%s udp=peer\n",
               NG_RM_PATH, g_prio, action_name((uint8_t)g_fallback));
    }
    fflush(stdout);
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO, "started path=%s prio=%d fallback=%s",
               NG_RM_PATH, g_prio, action_name((uint8_t)g_fallback));
    }

    while (!atomic_load(&g_stop)) {
        /* 100 ms receive timeout so an idle loop still re-checks g_stop. */
        uint64_t rx_to_ns = 100000000ull;
        TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &rx_to_ns, NULL);
        if (dispatch_block(ctp) == NULL) {
            /* Signal or idle timeout: no message, so just re-check g_stop. */
            if (errno == EINTR || errno == ETIMEDOUT)
                continue;
            int err = errno;
            perror("dispatch_block");
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_ERROR,
                       "dispatch_block failed: %s", strerror(err));
            }
            exit_code = 1;
            break;
        }
        dispatch_handler(ctp);
    }

    atomic_store(&g_stop, 1);
    pthread_join(send_tid, NULL);
    pthread_join(loop_tid, NULL);
    resmgr_detach(dpp, rm_id, _RESMGR_DETACH_ALL);
    dispatch_context_free(ctp);
    dispatch_destroy(dpp);
    if (g_udp_fd >= 0)
        close(g_udp_fd);

    return exit_code;
}
