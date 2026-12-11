#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 Telemetry Ingress (telemetry_rx).
 *
 * Owns UDP port 47910 (configurable), validates incoming frames with
 * ng_decode / ng_freshness_check / ng_seq_check / ng_telemetry_ranges_ok,
 * and forwards accepted telemetry, proposals, peer address, and rx stats
 * to safety_rm via /dev/navguard/control (devctl + write).
 */

#include <arpa/inet.h>
#include <ctype.h>
#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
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
#include <sys/neutrino.h>
#include <sys/slog2.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#include "ng_devctl.h"
#include "ng_ipc.h"
#include "ng_protocol.h"
#include "packet_validation.h"

#define NG_RX_BUF_SIZE (NG_HEADER_SIZE + NG_MAX_PAYLOAD + NG_CRC_SIZE)
#define NG_STATS_PERIOD_NS 100000000ull  /* 100 ms */
#define NG_SESSION_GAP_NS  1000000000ull /* 1000 ms */
#define NG_RM_IO_TIMEOUT_NS 50000000ull  /* 50 ms */

static atomic_int      g_stop = 0;
static atomic_int      reset_busy = 0;
static slog2_buffer_t  g_slog = NULL;
static int             g_sock_fd = -1;
static uint16_t        g_port = 47910u;
static int             g_prio = 30;

static int rm_devctl_once(int fd, int dcmd, void *data, size_t nbytes);

static uint64_t monotonic_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static void on_signal(int sig)
{
    (void)sig;
    atomic_store(&g_stop, 1);
}

static void init_slog2(void)
{
    slog2_buffer_set_config_t cfg;
    memset(&cfg, 0, sizeof cfg);
    cfg.buffer_set_name = "navguard_telemetry_rx";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "telemetry";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) != 0)
        g_slog = NULL;
}

static int is_rm_disconnect_err(int err)
{
    return (err == EBADF || err == ENOENT || err == ENXIO ||
            err == ESRCH || err == ECONNRESET || err == EPIPE ||
            err == ETIMEDOUT);
}

typedef struct {
    int          fd;
    int          have_peer;
    int          peer_synced;
    ng_rm_peer_t last_peer;
    int          stats_dirty;
} rm_conn_t;

static void handle_rm_disconnect(rm_conn_t *conn)
{
    if (conn->fd >= 0) {
        close(conn->fd);
        conn->fd = -1;
    }
    conn->peer_synced = 0;
    conn->stats_dirty = 1;
}

static int sync_rm_state(rm_conn_t *conn, const ng_rm_rxstats_t *stats)
{
    if (conn->fd < 0)
        return -1;

    if (conn->have_peer && !conn->peer_synced) {
        int rc = rm_devctl_once(conn->fd, NG_DCMD_SET_PEER, &conn->last_peer,
                                sizeof conn->last_peer);
        if (rc == EOK) {
            conn->peer_synced = 1;
        } else if (is_rm_disconnect_err(rc)) {
            handle_rm_disconnect(conn);
            return -1;
        }
    }

    if (conn->stats_dirty && stats != NULL) {
        uint64_t total = (uint64_t)stats->rx_ok + stats->dup_rej + stats->old_rej +
                         stats->stale_rej + stats->crc_rej + stats->bad_rej +
                         stats->range_rej + stats->fault_rx;
        if (total > 0u) {
            ng_rm_rxstats_t copy = *stats;
            int rc = rm_devctl_once(conn->fd, NG_DCMD_SET_RX_STATS, &copy, sizeof copy);
            if (rc == EOK) {
                conn->stats_dirty = 0;
            } else if (is_rm_disconnect_err(rc)) {
                handle_rm_disconnect(conn);
                return -1;
            }
        } else {
            conn->stats_dirty = 0;
        }
    }

    return 0;
}

static int ensure_rm_open(rm_conn_t *conn, const ng_rm_rxstats_t *stats)
{
    int logged_once = 0;
    struct timespec retry_delay = { 0, 50000000L }; /* 50 ms */

    if (conn->fd >= 0)
        return sync_rm_state(conn, stats);

    while (!atomic_load(&g_stop)) {
        int fd = open(NG_RM_PATH, O_RDWR);
        if (fd >= 0) {
            conn->fd = fd;
            if (sync_rm_state(conn, stats) != 0)
                continue;
            if (logged_once) {
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_INFO, "connected to %s", NG_RM_PATH);
                printf("telemetry_rx: connected to %s\n", NG_RM_PATH);
                fflush(stdout);
            }
            return 0;
        }
        if (!logged_once) {
            int e = errno;
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING, "open(%s) failed: %s (retrying)",
                       NG_RM_PATH, strerror(e));
            }
            fprintf(stderr, "telemetry_rx: open(%s) failed: %s (retrying every 50 ms)\n",
                    NG_RM_PATH, strerror(e));
            logged_once = 1;
        }
        nanosleep(&retry_delay, NULL);
    }

    return -1;
}

static int rm_devctl_once(int fd, int dcmd, void *data, size_t nbytes)
{
    struct sigevent ev;
    SIGEV_UNBLOCK_INIT(&ev);
    uint64_t timeout_ns = NG_RM_IO_TIMEOUT_NS;
    int trc = TimerTimeout(CLOCK_MONOTONIC,
                           _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                           &ev, &timeout_ns, NULL);
    if (trc == -1)
        return errno;
    return devctl(fd, dcmd, data, nbytes, NULL);
}

static ssize_t rm_write_once(int fd, const void *buf, size_t nbytes)
{
    struct sigevent ev;
    SIGEV_UNBLOCK_INIT(&ev);
    uint64_t timeout_ns = NG_RM_IO_TIMEOUT_NS;
    int trc = TimerTimeout(CLOCK_MONOTONIC,
                           _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                           &ev, &timeout_ns, NULL);
    if (trc == -1) {
        errno = ETIMEDOUT;
        return -1;
    }
    return write(fd, buf, nbytes);
}

static int rm_devctl(rm_conn_t *conn, const ng_rm_rxstats_t *stats,
                     int dcmd, void *data, size_t nbytes)
{
    for (int attempt = 0; attempt < 2; attempt++) {
        if (ensure_rm_open(conn, stats) != 0)
            return -1;
        int rc = rm_devctl_once(conn->fd, dcmd, data, nbytes);
        if (rc == EOK)
            return 0;
        if (is_rm_disconnect_err(rc)) {
            handle_rm_disconnect(conn);
            continue;
        }
        return -1;
    }
    return -1;
}

static int rm_write_proposal(rm_conn_t *conn, const ng_rm_rxstats_t *stats,
                             const ng_proposal_t *prop)
{
    for (int attempt = 0; attempt < 2; attempt++) {
        if (ensure_rm_open(conn, stats) != 0)
            return -1;
        ssize_t w = rm_write_once(conn->fd, prop, sizeof *prop);
        if (w == (ssize_t)sizeof *prop)
            return 0;
        int e = (w < 0) ? errno : EIO;
        if (is_rm_disconnect_err(e)) {
            handle_rm_disconnect(conn);
            continue;
        }
        return -1;
    }
    return -1;
}

static int send_ipc_cmd_timeout(int *coid, const char *name, uint32_t cmd_id,
                                const char *label, uint64_t timeout_ms)
{
    if (*coid < 0) {
        *coid = name_open(name, 0);
        if (*coid < 0) {
            int e = errno;
            if (strcmp(name, NG_SUP_NAME) == 0) {
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "fault %s: supervisor (%s) is not running: %s",
                           label, name, strerror(e));
                }
                printf("telemetry_rx: fault %s: supervisor (%s) is not running: %s\n",
                       label, name, strerror(e));
            } else {
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "fault %s: name_open(%s) failed: %s",
                           label, name, strerror(e));
                }
                printf("telemetry_rx: fault %s: name_open(%s) failed: %s\n",
                       label, name, strerror(e));
            }
            fflush(stdout);
            return -1;
        }
    }

    ng_ipc_cmd_t cmd;
    memset(&cmd, 0, sizeof cmd);
    cmd.type = NG_IPC_TYPE;
    cmd.subtype = 0u;
    cmd.cmd = cmd_id;
    cmd.arg_ms = 0u;

    struct sigevent ev;
    SIGEV_UNBLOCK_INIT(&ev);
    uint64_t timeout_ns = timeout_ms * 1000000ull;
    TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                 &ev, &timeout_ns, NULL);
    long rc = MsgSend(*coid, &cmd, sizeof cmd, NULL, 0);
    if (rc == -1) {
        int e = errno;
        name_close(*coid);
        *coid = -1;
        if (e != ETIMEDOUT) {
            *coid = name_open(name, 0);
            if (*coid >= 0) {
                timeout_ns = timeout_ms * 1000000ull;
                SIGEV_UNBLOCK_INIT(&ev);
                TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                             &ev, &timeout_ns, NULL);
                rc = MsgSend(*coid, &cmd, sizeof cmd, NULL, 0);
                if (rc == -1) {
                    e = errno;
                    name_close(*coid);
                    *coid = -1;
                }
            }
        }
        if (rc == -1) {
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "fault %s -> %s failed: %s", label, name, strerror(e));
            }
            printf("telemetry_rx: fault %s -> %s failed: %s\n",
                   label, name, strerror(e));
            fflush(stdout);
            return -1;
        }
    }

    if (rc == EOK) {
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_INFO, "fault %s -> %s OK", label, name);
        printf("telemetry_rx: fault %s -> %s OK\n", label, name);
        fflush(stdout);
        return 0;
    }

    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "fault %s -> %s reply status=%ld (%s)",
               label, name, rc, strerror((int)rc));
    }
    printf("telemetry_rx: fault %s -> %s reply status=%ld (%s)\n",
           label, name, rc, strerror((int)rc));
    fflush(stdout);
    return 1;
}

static void send_ipc_cmd(int *coid, const char *name, uint32_t cmd_id,
                         const char *label)
{
    (void)send_ipc_cmd_timeout(coid, name, cmd_id, label, 100ull);
}

static void *operator_reset_thread(void *arg)
{
    (void)arg;

    int sup_coid = -1;
    int sup_rc = send_ipc_cmd_timeout(&sup_coid, NG_SUP_NAME,
                                      NG_CMD_SUP_OPERATOR_RESET,
                                      "operator_reset", 1500ull);
    if (sup_coid >= 0)
        name_close(sup_coid);

    if (sup_rc == -1) {
        int fd = open(NG_RM_PATH, O_RDWR);
        int rc = -1;
        if (fd >= 0) {
            if (rm_devctl_once(fd, NG_DCMD_OPERATOR_RESET, NULL, 0) == EOK)
                rc = 0;
            close(fd);
        }
        if (g_slog != NULL) {
            slog2f(g_slog, 0, (rc == 0) ? SLOG2_INFO : SLOG2_WARNING,
                   "fault operator_reset -> safety_rm %s",
                   (rc == 0) ? "OK" : "refused/failed");
        }
        printf("telemetry_rx: fault operator_reset -> safety_rm %s\n",
               (rc == 0) ? "OK" : "refused/failed");
        fflush(stdout);
    }

    atomic_store(&reset_busy, 0);
    return NULL;
}

static void maybe_push_rx_stats(rm_conn_t *conn,
                                ng_rm_rxstats_t *stats,
                                ng_rm_rxstats_t *last_sent_stats,
                                uint64_t *last_stats_ns, int force)
{
    uint64_t total = (uint64_t)stats->rx_ok + stats->dup_rej + stats->old_rej +
                     stats->stale_rej + stats->crc_rej + stats->bad_rej +
                     stats->range_rej + stats->fault_rx;
    if (total == 0u)
        return;

    uint64_t now_ns = monotonic_ns();
    if (force || *last_stats_ns == 0u ||
        (now_ns - *last_stats_ns) >= NG_STATS_PERIOD_NS) {
        if (rm_devctl(conn, stats, NG_DCMD_SET_RX_STATS,
                      stats, sizeof *stats) == 0) {
            *last_sent_stats = *stats;
            *last_stats_ns = now_ns;
            conn->stats_dirty = 0;
        }
    }
}

static void maybe_reset_session(const char *kind, ng_seq_tracker_t *tracker,
                                uint64_t last_rx_ns, uint64_t now_ns,
                                uint32_t seq, uint32_t *session_resets)
{
    if (!tracker->have_last)
        return;
    if ((now_ns - last_rx_ns) <= NG_SESSION_GAP_NS)
        return;

    /*
     * After 1000 ms without telemetry safety_rm is already in FAILSAFE
     * (500 ms rule) and recovery still requires the full
     * FAILSAFE -> DEGRADED -> NORMAL hold, so accepting a new session
     * cannot skip any safety step.
     */
    uint64_t gap_ms = (now_ns - last_rx_ns) / 1000000ull;
    tracker->have_last = 0;
    tracker->last_t_us = 0u;
    (*session_resets)++;

    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "new %s session (gap=%llums seq=%u session_resets=%u)",
               kind, (unsigned long long)gap_ms, (unsigned)seq,
               (unsigned)*session_resets);
    }
    printf("telemetry_rx: new %s session (gap=%llu ms seq=%u session_resets=%u)\n",
           kind, (unsigned long long)gap_ms, (unsigned)seq,
           (unsigned)*session_resets);
    fflush(stdout);
}

static void *rx_thread(void *arg)
{
    (void)arg;

    sigset_t unblk;
    sigemptyset(&unblk);
    sigaddset(&unblk, SIGINT);
    sigaddset(&unblk, SIGTERM);
    pthread_sigmask(SIG_UNBLOCK, &unblk, NULL);

    rm_conn_t conn;
    memset(&conn, 0, sizeof conn);
    conn.fd = -1;
    int est_coid = -1;
    int sup_coid = -1;

    if (ensure_rm_open(&conn, NULL) != 0)
        return NULL;

    ng_seq_tracker_t telem_tracker;
    ng_seq_tracker_t prop_tracker;
    memset(&telem_tracker, 0, sizeof telem_tracker);
    memset(&prop_tracker, 0, sizeof prop_tracker);
    uint64_t last_telem_rx_ns = 0u;
    uint64_t last_prop_rx_ns = 0u;
    uint32_t session_resets = 0u;

    ng_rm_rxstats_t stats;
    memset(&stats, 0, sizeof stats);
    ng_rm_rxstats_t last_sent_stats;
    memset(&last_sent_stats, 0, sizeof last_sent_stats);
    uint64_t last_stats_ns = 0u;

    uint8_t buf[NG_RX_BUF_SIZE];

    while (!atomic_load(&g_stop)) {
        struct sockaddr_in src_addr;
        socklen_t src_len = sizeof src_addr;
        memset(&src_addr, 0, sizeof src_addr);

        ssize_t n = recvfrom(g_sock_fd, buf, sizeof buf, 0,
                             (struct sockaddr *)&src_addr, &src_len);
        if (n < 0) {
            int e = errno;
            if (e == EINTR)
                continue;
            if (e == EAGAIN || e == EWOULDBLOCK) {
                int force = (memcmp(&stats, &last_sent_stats, sizeof stats) != 0) ||
                            conn.stats_dirty ||
                            (conn.have_peer && !conn.peer_synced);
                maybe_push_rx_stats(&conn, &stats,
                                    &last_sent_stats, &last_stats_ns, force);
                continue;
            }
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_WARNING, "recvfrom failed: %s", strerror(e));
            continue;
        }

        if ((size_t)n > sizeof buf) {
            stats.bad_rej++;
            stats.last_err = (int32_t)NG_E_LEN;
            maybe_push_rx_stats(&conn, &stats,
                                &last_sent_stats, &last_stats_ns, 1);
            continue;
        }

        ng_header_t hdr;
        const uint8_t *payload = NULL;
        int dec_rc = ng_decode(buf, (size_t)n, &hdr, &payload);
        if (dec_rc == NG_E_CRC) {
            stats.crc_rej++;
            stats.last_err = (int32_t)dec_rc;
            maybe_push_rx_stats(&conn, &stats,
                                &last_sent_stats, &last_stats_ns, 1);
            continue;
        }
        if (dec_rc != NG_OK) {
            stats.bad_rej++;
            stats.last_err = (int32_t)dec_rc;
            maybe_push_rx_stats(&conn, &stats,
                                &last_sent_stats, &last_stats_ns, 1);
            continue;
        }

        int rejected = 0;

        switch (hdr.msg_type) {
        case NG_MSG_TELEMETRY: {
            uint64_t now_ns = monotonic_ns();
            maybe_reset_session("telemetry", &telem_tracker, last_telem_rx_ns,
                                now_ns, hdr.seq, &session_resets);
            if (ng_freshness_check(&telem_tracker, hdr.t_us) == NG_SEQ_STALE) {
                stats.stale_rej++;
                rejected = 1;
                break;
            }
            ng_seq_tracker_t tmp = telem_tracker;
            int seq_rc = ng_seq_check(&tmp, hdr.seq);
            if (seq_rc == NG_SEQ_DUPLICATE) {
                stats.dup_rej++;
                rejected = 1;
                break;
            }
            if (seq_rc == NG_SEQ_OLD) {
                stats.old_rej++;
                rejected = 1;
                break;
            }
            ng_telemetry_t telem;
            int tdec_rc = ng_decode_telemetry(payload, hdr.payload_len, &telem);
            if (tdec_rc != NG_OK) {
                stats.bad_rej++;
                stats.last_err = (int32_t)tdec_rc;
                rejected = 1;
                break;
            }
            if (ng_telemetry_ranges_ok(&telem) != NG_OK) {
                stats.range_rej++;
                rejected = 1;
                break;
            }
            telem_tracker = tmp;
            telem_tracker.last_t_us = hdr.t_us;
            last_telem_rx_ns = now_ns;

            ng_rm_telem_t msg;
            memset(&msg, 0, sizeof msg);
            msg.telem = telem;
            if (rm_devctl(&conn, &stats, NG_DCMD_SET_TELEMETRY,
                          &msg, sizeof msg) == 0) {
                stats.rx_ok++;
            } else {
                stats.bad_rej++;
                stats.last_err = -1;
                rejected = 1;
            }
            break;
        }

        case NG_MSG_PROPOSAL: {
            uint64_t now_ns = monotonic_ns();
            maybe_reset_session("proposal", &prop_tracker, last_prop_rx_ns,
                                now_ns, hdr.seq, &session_resets);
            if (ng_freshness_check(&prop_tracker, hdr.t_us) == NG_SEQ_STALE) {
                stats.stale_rej++;
                rejected = 1;
                break;
            }
            ng_seq_tracker_t tmp = prop_tracker;
            int seq_rc = ng_seq_check(&tmp, hdr.seq);
            if (seq_rc == NG_SEQ_DUPLICATE) {
                stats.dup_rej++;
                rejected = 1;
                break;
            }
            if (seq_rc == NG_SEQ_OLD) {
                stats.old_rej++;
                rejected = 1;
                break;
            }
            ng_proposal_t prop;
            int pdec_rc = ng_decode_proposal(payload, hdr.payload_len, &prop);
            if (pdec_rc != NG_OK) {
                stats.bad_rej++;
                stats.last_err = (int32_t)pdec_rc;
                rejected = 1;
                break;
            }
            prop_tracker = tmp;
            prop_tracker.last_t_us = hdr.t_us;
            last_prop_rx_ns = now_ns;

            if (rm_write_proposal(&conn, &stats, &prop) == 0) {
                stats.rx_ok++;
            } else {
                stats.bad_rej++;
                stats.last_err = -1;
                rejected = 1;
            }
            break;
        }

        case NG_MSG_FAULT: {
            uint64_t fault_now_ns = monotonic_ns();
            stats.fault_rx++;
            stats.last_fault_t_us = fault_now_ns / 1000ull;
            stats.last_fault_id = NG_FAULT_ID_NONE;

            char ftxt[NG_MAX_PAYLOAD + 1u];
            size_t flen = (hdr.payload_len <= NG_MAX_PAYLOAD)
                ? (size_t)hdr.payload_len
                : (size_t)NG_MAX_PAYLOAD;
            for (size_t i = 0u; i < flen; i++) {
                unsigned char c = payload[i];
                ftxt[i] = isprint(c) ? (char)tolower(c) : ' ';
            }
            ftxt[flen] = '\0';

            char *word = ftxt;
            while (*word != '\0' && isspace((unsigned char)*word))
                word++;
            size_t wlen = strlen(word);
            while (wlen > 0u && isspace((unsigned char)word[wlen - 1u]))
                word[--wlen] = '\0';

            if (strcmp(word, "estimator_freeze") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_FREEZE;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_FREEZE, word);
            } else if (strcmp(word, "estimator_crash") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_CRASH;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_CRASH, word);
            } else if (strcmp(word, "estimator_startup_hang") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_STARTUP_HANG;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_STARTUP_HANG, word);
            } else if (strcmp(word, "estimator_nan") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_NAN;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_NAN, word);
            } else if (strcmp(word, "estimator_inf") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_INF;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_INF, word);
            } else if (strcmp(word, "estimator_extreme") == 0) {
                stats.last_fault_id = NG_FAULT_ID_EST_EXTREME;
                send_ipc_cmd(&est_coid, NG_EST_NAME, NG_CMD_EST_EXTREME, word);
            } else if (strcmp(word, "worker_restart") == 0) {
                stats.last_fault_id = NG_FAULT_ID_WORKER_RESTART;
                send_ipc_cmd(&sup_coid, NG_SUP_NAME, NG_CMD_SUP_RESTART_WORKER, word);
            } else if (strcmp(word, "safety_rm_crash") == 0) {
                stats.last_fault_id = NG_FAULT_ID_RM_CRASH;
                send_ipc_cmd(&sup_coid, NG_SUP_NAME, NG_CMD_SUP_RM_CRASH, word);
            } else if (strcmp(word, "safety_rm_stall") == 0) {
                stats.last_fault_id = NG_FAULT_ID_RM_STALL;
                send_ipc_cmd(&sup_coid, NG_SUP_NAME, NG_CMD_SUP_RM_STALL, word);
            } else if (strcmp(word, "cpu_stress_on") == 0) {
                stats.last_fault_id = NG_FAULT_ID_CPU_STRESS_ON;
                send_ipc_cmd(&sup_coid, NG_SUP_NAME, NG_CMD_SUP_STRESS_ON, word);
            } else if (strcmp(word, "cpu_stress_off") == 0) {
                stats.last_fault_id = NG_FAULT_ID_CPU_STRESS_OFF;
                send_ipc_cmd(&sup_coid, NG_SUP_NAME, NG_CMD_SUP_STRESS_OFF, word);
            } else if (strcmp(word, "operator_reset") == 0) {
                stats.last_fault_id = NG_FAULT_ID_OPERATOR_RESET;
                if (atomic_exchange(&reset_busy, 1) == 0) {
                    pthread_t tid;
                    pthread_attr_t attr;
                    pthread_attr_init(&attr);
                    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
                    int prc = pthread_create(&tid, &attr, operator_reset_thread, NULL);
                    pthread_attr_destroy(&attr);
                    if (prc != 0) {
                        atomic_store(&reset_busy, 0);
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "operator_reset: pthread_create failed: %s",
                                   strerror(prc));
                        }
                        printf("telemetry_rx: operator_reset: pthread_create failed: %s\n",
                               strerror(prc));
                        fflush(stdout);
                    }
                }
            } else if (strcmp(word, "timing_reset") == 0) {
                stats.last_fault_id = NG_FAULT_ID_TIMING_RESET;
                int rc = rm_devctl(&conn, &stats,
                                   NG_DCMD_RESET_TIMING, NULL, 0);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, (rc == 0) ? SLOG2_INFO : SLOG2_WARNING,
                           "fault timing_reset -> safety_rm %s",
                           (rc == 0) ? "OK" : "failed");
                }
                printf("telemetry_rx: fault timing_reset -> safety_rm %s\n",
                       (rc == 0) ? "OK" : "failed");
                fflush(stdout);
            } else {
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "unknown fault frame ignored: %s", word);
                }
                printf("telemetry_rx: unknown fault frame ignored: %s\n", word);
                fflush(stdout);
            }

            if (rm_devctl(&conn, &stats, NG_DCMD_SET_RX_STATS,
                          &stats, sizeof stats) == 0) {
                last_sent_stats = stats;
                last_stats_ns = fault_now_ns;
                conn.stats_dirty = 0;
            } else {
                conn.stats_dirty = 1;
            }
            break;
        }

        default:
            stats.bad_rej++;
            stats.last_err = (int32_t)NG_E_TYPE;
            rejected = 1;
            break;
        }

        /*
         * Learn the peer only after an accepted telemetry, proposal or known
         * fault frame, so rejected or unknown traffic cannot move it.
         */
        int accepted = !rejected &&
                       (hdr.msg_type == NG_MSG_TELEMETRY ||
                        hdr.msg_type == NG_MSG_PROPOSAL ||
                        (hdr.msg_type == NG_MSG_FAULT &&
                         stats.last_fault_id != NG_FAULT_ID_NONE));
        if (accepted &&
            src_addr.sin_family == AF_INET &&
            (size_t)src_len >= sizeof(struct sockaddr_in)) {
            ng_rm_peer_t peer;
            memset(&peer, 0, sizeof peer);
            peer.ipv4_be = src_addr.sin_addr.s_addr;
            peer.port_be = src_addr.sin_port;
            if (!conn.have_peer || !conn.peer_synced ||
                peer.ipv4_be != conn.last_peer.ipv4_be ||
                peer.port_be != conn.last_peer.port_be) {
                int peer_changed = (!conn.have_peer ||
                                    peer.ipv4_be != conn.last_peer.ipv4_be ||
                                    peer.port_be != conn.last_peer.port_be);
                conn.last_peer = peer;
                conn.have_peer = 1;
                conn.peer_synced = 0;
                if (rm_devctl(&conn, &stats, NG_DCMD_SET_PEER,
                              &peer, sizeof peer) == 0) {
                    conn.peer_synced = 1;
                    if (peer_changed) {
                        char ipstr[INET_ADDRSTRLEN];
                        if (inet_ntop(AF_INET, &src_addr.sin_addr,
                                      ipstr, sizeof ipstr) == NULL) {
                            snprintf(ipstr, sizeof ipstr, "?");
                        }
                        unsigned pport = (unsigned)ntohs(peer.port_be);
                        if (g_slog != NULL)
                            slog2f(g_slog, 0, SLOG2_INFO, "peer %s:%u", ipstr, pport);
                        printf("telemetry_rx: peer %s:%u\n", ipstr, pport);
                        fflush(stdout);
                    }
                }
            }
        }

        maybe_push_rx_stats(&conn, &stats,
                            &last_sent_stats, &last_stats_ns, rejected);
    }

    if (est_coid >= 0)
        name_close(est_coid);
    if (sup_coid >= 0)
        name_close(sup_coid);
    if (conn.fd >= 0)
        close(conn.fd);

    return NULL;
}

static void usage(const char *prog)
{
    fprintf(stderr, "usage: %s [-p port] [-r prio] [-K]\n"
                    "  -K  accepted for compatibility (no-op; estimator owns heartbeat)\n",
            prog);
}

int main(int argc, char **argv)
{
    int opt;
    while ((opt = getopt(argc, argv, "p:r:K")) != -1) {
        switch (opt) {
        case 'p': {
            long p = strtol(optarg, NULL, 10);
            if (p <= 0 || p > 65535) {
                fprintf(stderr, "invalid port: %s\n", optarg);
                return 1;
            }
            g_port = (uint16_t)p;
            break;
        }
        case 'r':
            g_prio = atoi(optarg);
            if (g_prio < 1 || g_prio > 255) {
                fprintf(stderr, "invalid priority: %s\n", optarg);
                return 1;
            }
            break;
        case 'K':
            /* Accepted for compatibility; estimator is the only heartbeat writer. */
            break;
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
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    g_sock_fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (g_sock_fd < 0) {
        perror("socket");
        return 1;
    }

    int reuse = 1;
    setsockopt(g_sock_fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);

    struct timeval rcv_tv;
    rcv_tv.tv_sec = 0;
    rcv_tv.tv_usec = 100000; /* 100 ms */
    if (setsockopt(g_sock_fd, SOL_SOCKET, SO_RCVTIMEO, &rcv_tv, sizeof rcv_tv) < 0) {
        perror("setsockopt(SO_RCVTIMEO)");
    }

    struct sockaddr_in bind_addr;
    memset(&bind_addr, 0, sizeof bind_addr);
    bind_addr.sin_family = AF_INET;
    bind_addr.sin_addr.s_addr = htonl(INADDR_ANY);
    bind_addr.sin_port = htons(g_port);
    if (bind(g_sock_fd, (struct sockaddr *)&bind_addr, sizeof bind_addr) < 0) {
        perror("bind");
        close(g_sock_fd);
        return 1;
    }

    /* Block SIGINT/SIGTERM in main so rx_thread receives them and interrupts I/O. */
    sigset_t blk;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    pthread_sigmask(SIG_BLOCK, &blk, NULL);

    pthread_attr_t rattr;
    struct sched_param sp;
    pthread_attr_init(&rattr);
    pthread_attr_setinheritsched(&rattr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&rattr, SCHED_FIFO);
    memset(&sp, 0, sizeof sp);
    sp.sched_priority = g_prio;
    pthread_attr_setschedparam(&rattr, &sp);

    pthread_t rx_tid;
    int prc = pthread_create(&rx_tid, &rattr, rx_thread, NULL);
    pthread_attr_destroy(&rattr);
    if (prc != 0) {
        fprintf(stderr, "telemetry_rx: SCHED_FIFO prio %d failed (%s), using normal priority\n",
                g_prio, strerror(prc));
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "SCHED_FIFO prio %d failed (%s), using normal priority",
                   g_prio, strerror(prc));
        }
        prc = pthread_create(&rx_tid, NULL, rx_thread, NULL);
        if (prc != 0) {
            fprintf(stderr, "pthread_create(rx_thread): %s\n", strerror(prc));
            close(g_sock_fd);
            return 1;
        }
    }

    printf("telemetry_rx: port=%u prio=%d heartbeat=estimator-only\n",
           (unsigned)g_port, g_prio);
    fflush(stdout);
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "started port=%u prio=%d heartbeat=estimator-only",
               (unsigned)g_port, g_prio);
    }

    pthread_join(rx_tid, NULL);
    close(g_sock_fd);
    return 0;
}
