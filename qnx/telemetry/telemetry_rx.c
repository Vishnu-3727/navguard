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
#include <sys/slog2.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "ng_devctl.h"
#include "ng_protocol.h"
#include "packet_validation.h"

#define NG_RX_BUF_SIZE (NG_HEADER_SIZE + NG_MAX_PAYLOAD + NG_CRC_SIZE)
#define NG_STATS_PERIOD_NS 100000000ull /* 100 ms */

static atomic_int      g_stop = 0;
static slog2_buffer_t  g_slog = NULL;
static int             g_sock_fd = -1;
static uint16_t        g_port = 47910u;
static int             g_prio = 30;
static int             g_disable_hb = 0;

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
            err == ESRCH || err == ECONNRESET || err == EPIPE);
}

static int ensure_rm_open(int *rm_fd)
{
    int logged_once = 0;
    struct timespec retry_delay = { 0, 500000000L }; /* 500 ms */

    if (*rm_fd >= 0)
        return 0;

    while (!atomic_load(&g_stop)) {
        int fd = open(NG_RM_PATH, O_RDWR);
        if (fd >= 0) {
            *rm_fd = fd;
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
            fprintf(stderr, "telemetry_rx: open(%s) failed: %s (retrying every 500 ms)\n",
                    NG_RM_PATH, strerror(e));
            logged_once = 1;
        }
        nanosleep(&retry_delay, NULL);
    }

    return -1;
}

static void handle_rm_disconnect(int *rm_fd, int *has_last_peer)
{
    if (*rm_fd >= 0) {
        close(*rm_fd);
        *rm_fd = -1;
    }
    *has_last_peer = 0;
}

static int rm_devctl(int *rm_fd, int *has_last_peer, int dcmd,
                     void *data, size_t nbytes)
{
    for (int attempt = 0; attempt < 2; attempt++) {
        if (ensure_rm_open(rm_fd) != 0)
            return -1;
        int rc = devctl(*rm_fd, dcmd, data, nbytes, NULL);
        if (rc == EOK)
            return 0;
        if (is_rm_disconnect_err(rc)) {
            handle_rm_disconnect(rm_fd, has_last_peer);
            continue;
        }
        return -1;
    }
    return -1;
}

static int rm_write_proposal(int *rm_fd, int *has_last_peer,
                             const ng_proposal_t *prop)
{
    for (int attempt = 0; attempt < 2; attempt++) {
        if (ensure_rm_open(rm_fd) != 0)
            return -1;
        ssize_t w = write(*rm_fd, prop, sizeof *prop);
        if (w == (ssize_t)sizeof *prop)
            return 0;
        int e = (w < 0) ? errno : EIO;
        if (is_rm_disconnect_err(e)) {
            handle_rm_disconnect(rm_fd, has_last_peer);
            continue;
        }
        return -1;
    }
    return -1;
}

static void *rx_thread(void *arg)
{
    (void)arg;

    sigset_t unblk;
    sigemptyset(&unblk);
    sigaddset(&unblk, SIGINT);
    sigaddset(&unblk, SIGTERM);
    pthread_sigmask(SIG_UNBLOCK, &unblk, NULL);

    int rm_fd = -1;
    int has_last_peer = 0;
    ng_rm_peer_t last_peer;
    memset(&last_peer, 0, sizeof last_peer);

    if (ensure_rm_open(&rm_fd) != 0)
        return NULL;

    ng_seq_tracker_t telem_tracker;
    ng_seq_tracker_t prop_tracker;
    memset(&telem_tracker, 0, sizeof telem_tracker);
    memset(&prop_tracker, 0, sizeof prop_tracker);

    ng_rm_rxstats_t stats;
    memset(&stats, 0, sizeof stats);
    uint64_t last_stats_ns = 0u;

    uint8_t buf[NG_RX_BUF_SIZE];

    while (!atomic_load(&g_stop)) {
        struct sockaddr_in src_addr;
        socklen_t src_len = sizeof src_addr;
        memset(&src_addr, 0, sizeof src_addr);

        ssize_t n = recvfrom(g_sock_fd, buf, sizeof buf, 0,
                             (struct sockaddr *)&src_addr, &src_len);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_WARNING, "recvfrom failed: %s", strerror(errno));
            continue;
        }

        if ((size_t)n > sizeof buf) {
            stats.bad_rej++;
            continue;
        }

        ng_header_t hdr;
        const uint8_t *payload = NULL;
        int dec_rc = ng_decode(buf, (size_t)n, &hdr, &payload);
        if (dec_rc == NG_E_CRC) {
            stats.crc_rej++;
            continue;
        }
        if (dec_rc != NG_OK) {
            stats.bad_rej++;
            continue;
        }

        if (src_addr.sin_family == AF_INET &&
            (size_t)src_len >= sizeof(struct sockaddr_in)) {
            ng_rm_peer_t peer;
            memset(&peer, 0, sizeof peer);
            peer.ipv4_be = src_addr.sin_addr.s_addr;
            peer.port_be = src_addr.sin_port;
            if (!has_last_peer ||
                peer.ipv4_be != last_peer.ipv4_be ||
                peer.port_be != last_peer.port_be) {
                if (rm_devctl(&rm_fd, &has_last_peer, NG_DCMD_SET_PEER,
                              &peer, sizeof peer) == 0) {
                    last_peer = peer;
                    has_last_peer = 1;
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

        switch (hdr.msg_type) {
        case NG_MSG_TELEMETRY: {
            if (ng_freshness_check(&telem_tracker, hdr.t_us) == NG_SEQ_STALE) {
                stats.stale_rej++;
                break;
            }
            ng_seq_tracker_t tmp = telem_tracker;
            int seq_rc = ng_seq_check(&tmp, hdr.seq);
            if (seq_rc == NG_SEQ_DUPLICATE) {
                stats.dup_rej++;
                break;
            }
            if (seq_rc == NG_SEQ_OLD) {
                stats.old_rej++;
                break;
            }
            ng_telemetry_t telem;
            if (ng_decode_telemetry(payload, hdr.payload_len, &telem) != NG_OK) {
                stats.bad_rej++;
                break;
            }
            if (ng_telemetry_ranges_ok(&telem) != NG_OK) {
                stats.range_rej++;
                break;
            }
            telem_tracker = tmp;
            telem_tracker.last_t_us = hdr.t_us;

            ng_rm_telem_t msg;
            memset(&msg, 0, sizeof msg);
            msg.telem = telem;
            rm_devctl(&rm_fd, &has_last_peer, NG_DCMD_SET_TELEMETRY,
                      &msg, sizeof msg);
            stats.rx_ok++;
            break;
        }

        case NG_MSG_PROPOSAL: {
            ng_seq_tracker_t tmp = prop_tracker;
            int seq_rc = ng_seq_check(&tmp, hdr.seq);
            if (seq_rc == NG_SEQ_DUPLICATE) {
                stats.dup_rej++;
                break;
            }
            if (seq_rc == NG_SEQ_OLD) {
                stats.old_rej++;
                break;
            }
            ng_proposal_t prop;
            if (ng_decode_proposal(payload, hdr.payload_len, &prop) != NG_OK) {
                stats.bad_rej++;
                break;
            }
            prop_tracker = tmp;
            prop_tracker.last_t_us = hdr.t_us;

            rm_write_proposal(&rm_fd, &has_last_peer, &prop);
            stats.rx_ok++;

            if (!g_disable_hb) {
                /*
                 * Interim until the Task 15 estimator sends its own heartbeat:
                 * a valid proposal from the ground station counts as the
                 * navigation worker heartbeat, matching host/dev/fake_target.py.
                 */
                rm_devctl(&rm_fd, &has_last_peer, NG_DCMD_HEARTBEAT, NULL, 0);
            }
            break;
        }

        case NG_MSG_FAULT: {
            stats.fault_rx++;
            char ftxt[NG_MAX_PAYLOAD + 1u];
            size_t flen = (hdr.payload_len <= NG_MAX_PAYLOAD)
                ? (size_t)hdr.payload_len
                : (size_t)NG_MAX_PAYLOAD;
            for (size_t i = 0u; i < flen; i++) {
                unsigned char c = payload[i];
                ftxt[i] = isprint(c) ? (char)c : '.';
            }
            ftxt[flen] = '\0';
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_WARNING, "fault frame: %s", ftxt);
            printf("telemetry_rx: fault frame: %s\n", ftxt);
            fflush(stdout);
            break;
        }

        default:
            stats.bad_rej++;
            break;
        }

        if (stats.rx_ok > 0u) {
            uint64_t now_ns = monotonic_ns();
            if (last_stats_ns == 0u ||
                (now_ns - last_stats_ns) >= NG_STATS_PERIOD_NS) {
                if (rm_devctl(&rm_fd, &has_last_peer, NG_DCMD_SET_RX_STATS,
                              &stats, sizeof stats) == 0) {
                    last_stats_ns = now_ns;
                }
            }
        }
    }

    if (rm_fd >= 0)
        close(rm_fd);

    return NULL;
}

static void usage(const char *prog)
{
    fprintf(stderr, "usage: %s [-p port] [-r prio] [-K]\n", prog);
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
            g_disable_hb = 1;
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

    printf("telemetry_rx: port=%u prio=%d heartbeat=%s\n",
           (unsigned)g_port, g_prio, g_disable_hb ? "off" : "interim");
    fflush(stdout);
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO, "started port=%u prio=%d heartbeat=%s",
               (unsigned)g_port, g_prio, g_disable_hb ? "off" : "interim");
    }

    pthread_join(rx_tid, NULL);
    close(g_sock_fd);
    return 0;
}
