#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 Navigation Estimator Worker (estimator).
 *
 * Runs at normal priority, reads latest telemetry from safety_rm via
 * NG_DCMD_GET_TELEMETRY, computes a deterministic waypoint-following proposal
 * via ng_nav_step(), writes the 24-byte proposal to /dev/navguard/control,
 * and sends heartbeats to both safety_rm and (when present) the supervisor.
 *
 * Accepts fault-injection commands over QNX native IPC (name_attach NG_EST_NAME).
 * Has no authority to bypass the safety_rm command gate.
 */

#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/iomsg.h>
#include <sys/netmgr.h>
#include <sys/neutrino.h>
#include <sys/procmgr.h>
#include <sys/slog2.h>
#include <time.h>
#include <unistd.h>

#include "ng_config.h"
#include "nav_estimator.h"
#include "ng_devctl.h"
#include "ng_ipc.h"
#include "ng_protocol.h"

#define NG_EST_DEFAULT_PERIOD_MS 20u
#define NG_EST_DEFAULT_FREEZE_MS 1500u
#define NG_EST_DEFAULT_FAULT_MS  1000u
#define NG_SUP_OPEN_ATTEMPTS     10
#define NG_SUP_OPEN_RETRY_MS     100u
#define NG_RM_IO_TIMEOUT_NS      50000000ull /* 50 ms */

typedef union {
    struct _pulse pulse;
    ng_ipc_cmd_t  cmd;
    uint16_t      type;
} est_msg_t;

static atomic_int     g_stop = 0;
static slog2_buffer_t g_slog = NULL;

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
    cfg.buffer_set_name = "navguard_estimator";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "estimator";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) != 0)
        g_slog = NULL;
}

static int require_root_msg(const struct _msg_info *msg_info,
                            const char *cmd_name,
                            atomic_int *warned_flag)
{
    struct _client_info info;
    memset(&info, 0, sizeof info);
    if (ConnectClientInfo(msg_info->scoid, &info, 0) != 0) {
        if (g_slog != NULL && atomic_exchange(warned_flag, 1) == 0) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "ipc(%s) rejected: ConnectClientInfo failed: %s",
                   cmd_name, strerror(errno));
        }
        return EPERM;
    }
    if (info.cred.euid != 0) {
        if (g_slog != NULL && atomic_exchange(warned_flag, 1) == 0) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "ipc(%s) rejected: EPERM for pid=%d euid=%u",
                   cmd_name, (int)info.pid, (unsigned)info.cred.euid);
        }
        return EPERM;
    }
    return EOK;
}

static int check_est_msg_auth(const struct _msg_info *msg_info,
                              const est_msg_t *msg)
{
    static atomic_int warned_freeze = 0;
    static atomic_int warned_crash = 0;
    static atomic_int warned_startup_hang = 0;
    static atomic_int warned_nan = 0;
    static atomic_int warned_inf = 0;
    static atomic_int warned_extreme = 0;
    static atomic_int warned_unknown_cmd = 0;
    static atomic_int warned_unknown_msg = 0;

    const char *cmd_name = "UNKNOWN_MSG";
    atomic_int *warned_flag = &warned_unknown_msg;

    if (msg->type == NG_IPC_TYPE) {
        switch (msg->cmd.cmd) {
        case NG_CMD_EST_FREEZE:
            cmd_name = "FREEZE";
            warned_flag = &warned_freeze;
            break;
        case NG_CMD_EST_CRASH:
            cmd_name = "CRASH";
            warned_flag = &warned_crash;
            break;
        case NG_CMD_EST_STARTUP_HANG:
            cmd_name = "STARTUP_HANG";
            warned_flag = &warned_startup_hang;
            break;
        case NG_CMD_EST_NAN:
            cmd_name = "NAN";
            warned_flag = &warned_nan;
            break;
        case NG_CMD_EST_INF:
            cmd_name = "INF";
            warned_flag = &warned_inf;
            break;
        case NG_CMD_EST_EXTREME:
            cmd_name = "EXTREME";
            warned_flag = &warned_extreme;
            break;
        default:
            cmd_name = "UNKNOWN_CMD";
            warned_flag = &warned_unknown_cmd;
            break;
        }
    }

    return require_root_msg(msg_info, cmd_name, warned_flag);
}

static int is_rm_disconnect_err(int err)
{
    return (err == EBADF || err == ENOENT || err == ENXIO ||
            err == ESRCH || err == ECONNRESET || err == EPIPE ||
            err == ETIMEDOUT);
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

static int try_open_rm(int *rm_fd, int *warned_disconnected)
{
    if (*rm_fd >= 0)
        return 0;

    int fd = open(NG_RM_PATH, O_RDWR);
    if (fd >= 0) {
        *rm_fd = fd;
        if (*warned_disconnected) {
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_INFO, "reconnected to %s", NG_RM_PATH);
            printf("estimator: reconnected to %s\n", NG_RM_PATH);
            fflush(stdout);
            *warned_disconnected = 0;
        }
        return 0;
    }

    if (!*warned_disconnected) {
        int e = errno;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING, "open(%s) failed: %s",
                   NG_RM_PATH, strerror(e));
        }
        *warned_disconnected = 1;
    }
    return -1;
}

static void drop_privileges(uid_t uid, gid_t gid)
{
    /*
     * Abilities kept for non-root execution:
     *   - PROCMGR_AID_PUBLIC_CHANNEL: needed for maintaining the registered
     *     name_attach IPC channel.
     *   - PROCMGR_AID_CONNECTION: QNX 8.0 MsgSendPulse reference (SDP help,
     *     lib_ref m/msgsendpulse.html) states: "In order to send a pulse to a
     *     channel that was created by a different process with a different user
     *     ID, your process must have the PROCMGR_AID_CONNECTION ability
     *     enabled." The supervisor runs as uid 0 and the estimator drops to
     *     uid 1000, so this ability is required at MsgSendPulse time, not only
     *     at name_open time.
     *   - Trade-off: the non-root estimator can open connections (and send
     *     pulses to the root-owned supervisor channel), but it cannot spawn,
     *     fork, use I/O privileges, lock memory, raise priority, chroot,
     *     reboot, power off, or change uid/gid.
     *
     * Denied & locked for non-root:
     *   SPAWN, FORK, IO, MEM_LOCK, PRIORITY, CHROOT, REBOOT, POWER,
     *   SETUID, SETGID.
     */
    if (procmgr_ability(0,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_PUBLIC_CHANNEL,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AOP_LOCK | PROCMGR_AID_CONNECTION,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_SPAWN,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_FORK,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_IO,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_MEM_LOCK,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_PRIORITY,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_CHROOT,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_REBOOT,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_POWER,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_SETUID,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_SETGID,
        PROCMGR_AID_EOL) != 0) {
        int e = errno;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "procmgr_ability failed: %s", strerror(e));
        }
        fprintf(stderr, "estimator: procmgr_ability failed: %s\n", strerror(e));
        exit(EXIT_FAILURE);
    }

    if (setgroups(0, NULL) != 0) {
        int e = errno;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "setgroups(0, NULL) failed: %s", strerror(e));
        }
        fprintf(stderr, "estimator: setgroups(0, NULL) failed: %s\n", strerror(e));
        exit(EXIT_FAILURE);
    }

    if (setgid(gid) != 0) {
        int e = errno;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "setgid(%u) failed: %s", (unsigned)gid, strerror(e));
        }
        fprintf(stderr, "estimator: setgid(%u) failed: %s\n",
                (unsigned)gid, strerror(e));
        exit(EXIT_FAILURE);
    }

    if (setuid(uid) != 0) {
        int e = errno;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "setuid(%u) failed: %s", (unsigned)uid, strerror(e));
        }
        fprintf(stderr, "estimator: setuid(%u) failed: %s\n",
                (unsigned)uid, strerror(e));
        exit(EXIT_FAILURE);
    }

    if (getuid() != uid || geteuid() != uid) {
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "privilege drop verification failed: uid=%u euid=%u expected=%u",
                   (unsigned)getuid(), (unsigned)geteuid(), (unsigned)uid);
        }
        fprintf(stderr,
                "estimator: privilege drop verification failed: uid=%u euid=%u expected=%u\n",
                (unsigned)getuid(), (unsigned)geteuid(), (unsigned)uid);
        exit(EXIT_FAILURE);
    }

    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "privilege drop: uid=%u euid=%u gid=%u",
               (unsigned)getuid(), (unsigned)geteuid(), (unsigned)getgid());
    }
}

static void sleep_ms_interruptible(uint32_t ms)
{
    struct timespec req;
    req.tv_sec = (time_t)(ms / 1000u);
    req.tv_nsec = (long)((ms % 1000u) * 1000000ul);
    while (!atomic_load(&g_stop)) {
        struct timespec rem = { 0, 0 };
        if (nanosleep(&req, &rem) == 0)
            break;
        if (errno != EINTR)
            break;
        req = rem;
    }
}

static void usage(const char *prog)
{
    fprintf(stderr, "usage: %s [-u uid] [-g gid] [-P period_ms]\n", prog);
}

int main(int argc, char **argv)
{
    uid_t uid = (uid_t)NG_EST_DEFAULT_UID;
    gid_t gid = (gid_t)NG_EST_DEFAULT_GID;
    uint32_t period_ms = NG_EST_DEFAULT_PERIOD_MS;

    int opt;
    while ((opt = getopt(argc, argv, "u:g:P:")) != -1) {
        switch (opt) {
        case 'u': {
            long v = strtol(optarg, NULL, 10);
            if (v < 0) {
                fprintf(stderr, "invalid uid: %s\n", optarg);
                return 1;
            }
            uid = (uid_t)v;
            break;
        }
        case 'g': {
            long v = strtol(optarg, NULL, 10);
            if (v < 0) {
                fprintf(stderr, "invalid gid: %s\n", optarg);
                return 1;
            }
            gid = (gid_t)v;
            break;
        }
        case 'P': {
            long v = strtol(optarg, NULL, 10);
            if (v <= 0 || v > 10000) {
                fprintf(stderr, "invalid period_ms: %s\n", optarg);
                return 1;
            }
            period_ms = (uint32_t)v;
            break;
        }
        default:
            usage(argv[0]);
            return 1;
        }
    }

    const char *host_planner_env = getenv("NG_HOST_PLANNER");
    int host_planner_mode = (host_planner_env != NULL &&
                             strcmp(host_planner_env, "1") == 0);

    init_slog2();
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO, "starting period_ms=%u target_uid=%u target_gid=%u",
               (unsigned)period_ms, (unsigned)uid, (unsigned)gid);
        slog2f(g_slog, 0, SLOG2_INFO, "mode: %s (NG_HOST_PLANNER=%s)",
               host_planner_mode ? "host-planner" : "local-planner",
               (host_planner_env != NULL) ? host_planner_env : "<unset>");
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    name_attach_t *attach = name_attach(NULL, NG_EST_NAME, 0);
    if (attach == NULL) {
        perror("name_attach");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR, "name_attach(%s) failed: %s",
                   NG_EST_NAME, strerror(errno));
        }
        return 1;
    }

    int rm_fd = -1;
    int rm_warned = 0;
    try_open_rm(&rm_fd, &rm_warned);

    /*
     * Open the supervisor connection before drop_privileges (PROCMGR_AID_CONNECTION
     * is also retained for non-root MsgSendPulse and reconnection if needed).
     */
    int sup_coid = -1;
    int sup_err = 0;
    for (int attempt = 0; attempt < NG_SUP_OPEN_ATTEMPTS && !atomic_load(&g_stop); attempt++) {
        sup_coid = name_open(NG_SUP_NAME, 0);
        if (sup_coid >= 0)
            break;
        sup_err = errno;
        if (attempt + 1 < NG_SUP_OPEN_ATTEMPTS)
            sleep_ms_interruptible(NG_SUP_OPEN_RETRY_MS);
    }
    if (sup_coid >= 0) {
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_INFO, "connected to supervisor %s (coid=%d)",
                   NG_SUP_NAME, sup_coid);
        }
        printf("estimator: connected to supervisor %s\n", NG_SUP_NAME);
        fflush(stdout);
    } else {
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "name_open(%s) failed after %d attempts: %s",
                   NG_SUP_NAME, NG_SUP_OPEN_ATTEMPTS, strerror(sup_err));
        }
        printf("estimator: name_open(%s) failed after %d attempts: %s\n",
               NG_SUP_NAME, NG_SUP_OPEN_ATTEMPTS, strerror(sup_err));
        fflush(stdout);
    }

    drop_privileges(uid, gid);

    int self_coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid,
                                  _NTO_SIDE_CHANNEL, 0);
    if (self_coid == -1) {
        perror("ConnectAttach");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR, "ConnectAttach failed: %s",
                   strerror(errno));
        }
        if (sup_coid >= 0)
            name_close(sup_coid);
        if (rm_fd >= 0)
            close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    struct sigevent ev;
    /* Use explicit NG_HB_PULSE_PRIO rather than -1 for consistency. */
    SIGEV_PULSE_INIT(&ev, self_coid, NG_HB_PULSE_PRIO, NG_PULSE_TICK, 0);
    timer_t timer_id;
    if (timer_create(CLOCK_MONOTONIC, &ev, &timer_id) != 0) {
        perror("timer_create");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR, "timer_create failed: %s",
                   strerror(errno));
        }
        ConnectDetach(self_coid);
        if (sup_coid >= 0)
            name_close(sup_coid);
        if (rm_fd >= 0)
            close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    struct itimerspec its;
    its.it_value.tv_sec = (time_t)(period_ms / 1000u);
    its.it_value.tv_nsec = (long)((period_ms % 1000u) * 1000000ul);
    its.it_interval = its.it_value;
    if (timer_settime(timer_id, 0, &its, NULL) != 0) {
        perror("timer_settime");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR, "timer_settime failed: %s",
                   strerror(errno));
        }
        timer_delete(timer_id);
        ConnectDetach(self_coid);
        if (sup_coid >= 0)
            name_close(sup_coid);
        if (rm_fd >= 0)
            close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    ng_nav_t nav;
    ng_nav_init(&nav);

    int sup_hb_last_errno = 0;
    int sup_not_conn_warned = 0;
    int hb_hung = 0;

    printf("estimator: name=%s period_ms=%u uid=%u gid=%u\n",
           NG_EST_NAME, (unsigned)period_ms, (unsigned)getuid(), (unsigned)getgid());
    fflush(stdout);

    while (!atomic_load(&g_stop)) {
        est_msg_t msg;
        struct _msg_info msg_info;
        memset(&msg_info, 0, sizeof msg_info);
        int rcvid = MsgReceive(attach->chid, &msg, sizeof msg, &msg_info);
        if (rcvid == -1) {
            if (errno == EINTR)
                continue;
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING, "MsgReceive failed: %s",
                       strerror(errno));
            }
            break;
        }

        if (rcvid == 0) {
            /* Pulse */
            if (msg.pulse.code == NG_PULSE_TICK) {
                uint64_t now_ns = monotonic_ns();

                if (rm_fd < 0)
                    try_open_rm(&rm_fd, &rm_warned);

                ng_rm_telem_age_t ta;
                memset(&ta, 0, sizeof ta);
                ta.age_ns = UINT64_MAX;
                ta.valid = 0u;

                if (rm_fd >= 0) {
                    int rc = rm_devctl_once(rm_fd, NG_DCMD_GET_TELEMETRY,
                                            &ta, sizeof ta);
                    if (rc != EOK) {
                        if (is_rm_disconnect_err(rc)) {
                            close(rm_fd);
                            rm_fd = -1;
                            rm_warned = 1;
                        }
                        ta.age_ns = UINT64_MAX;
                        ta.valid = 0u;
                    }
                }

                ng_proposal_t prop;
                uint8_t conf = 0u;
                ng_nav_step(&nav, &ta.telem, ta.valid, ta.age_ns,
                            now_ns, &prop, &conf);

                if (!host_planner_mode && rm_fd >= 0) {
                    ssize_t w = rm_write_once(rm_fd, &prop, sizeof prop);
                    if (w != (ssize_t)sizeof prop) {
                        int e = (w < 0) ? errno : EIO;
                        if (is_rm_disconnect_err(e)) {
                            close(rm_fd);
                            rm_fd = -1;
                            rm_warned = 1;
                        }
                    }
                }

                if (!hb_hung && rm_fd >= 0) {
                    int rc = rm_devctl_once(rm_fd, NG_DCMD_HEARTBEAT, NULL, 0);
                    if (rc != EOK && is_rm_disconnect_err(rc)) {
                        close(rm_fd);
                        rm_fd = -1;
                        rm_warned = 1;
                    }
                }

                if (!hb_hung) {
                    if (sup_coid < 0) {
                        sup_coid = name_open(NG_SUP_NAME, 0);
                        if (sup_coid >= 0) {
                            sup_hb_last_errno = 0;
                            sup_not_conn_warned = 0;
                            if (g_slog != NULL) {
                                slog2f(g_slog, 0, SLOG2_INFO,
                                       "reconnected to supervisor %s (coid=%d)",
                                       NG_SUP_NAME, sup_coid);
                            }
                        }
                    }

                    if (sup_coid >= 0) {
                        if (MsgSendPulse(sup_coid, NG_HB_PULSE_PRIO,
                                         NG_PULSE_HEARTBEAT, 0) != 0) {
                            int e = errno;
                            if (e != sup_hb_last_errno) {
                                int policy = 0;
                                struct sched_param sp;
                                memset(&sp, 0, sizeof sp);
                                int p_rc = pthread_getschedparam(pthread_self(),
                                                                 &policy, &sp);
                                int cur_prio = (p_rc == 0) ? sp.sched_priority : -1;
                                if (g_slog != NULL) {
                                    slog2f(g_slog, 0, SLOG2_WARNING,
                                           "MsgSendPulse to supervisor failed: "
                                           "errno=%d (%s) cur_prio=%d",
                                           e, strerror(e), cur_prio);
                                }
                                sup_hb_last_errno = e;
                            }
                            if (e == ESRCH || e == EBADF) {
                                name_close(sup_coid);
                                sup_coid = -1;
                            }
                        } else {
                            sup_hb_last_errno = 0;
                            sup_not_conn_warned = 0;
                        }
                    } else if (!sup_not_conn_warned) {
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "supervisor heartbeat skipped: not connected");
                        }
                        sup_not_conn_warned = 1;
                    }
                }
            } else if (msg.pulse.code == _PULSE_CODE_DISCONNECT) {
                ConnectDetach(msg.pulse.scoid);
            } else if (msg.pulse.code == _PULSE_CODE_UNBLOCK) {
                MsgError((int)msg.pulse.value.sival_int, EINTR);
            }
            continue;
        }

        /* Message */
        if (msg.type == _IO_CONNECT) {
            MsgReply(rcvid, EOK, NULL, 0);
            continue;
        }

        if (check_est_msg_auth(&msg_info, &msg) != EOK) {
            MsgError(rcvid, EPERM);
            continue;
        }

        if (msg.type == NG_IPC_TYPE) {
            uint64_t now_ns = monotonic_ns();
            switch (msg.cmd.cmd) {
            case NG_CMD_EST_FREEZE: {
                uint32_t ms = (msg.cmd.arg_ms > 0u)
                                  ? msg.cmd.arg_ms
                                  : NG_EST_DEFAULT_FREEZE_MS;
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: FREEZE %u ms", (unsigned)ms);
                MsgReply(rcvid, EOK, NULL, 0);
                sleep_ms_interruptible(ms);
                break;
            }
            case NG_CMD_EST_CRASH:
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: CRASH");
                MsgReply(rcvid, EOK, NULL, 0);
                abort();
                break;
            case NG_CMD_EST_STARTUP_HANG:
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: STARTUP_HANG");
                hb_hung = 1;
                if (MsgReply(rcvid, EOK, NULL, 0) == -1 && g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "MsgReply(STARTUP_HANG) failed: %s", strerror(errno));
                }
                break;
            case NG_CMD_EST_NAN: {
                uint32_t ms = (msg.cmd.arg_ms > 0u)
                                  ? msg.cmd.arg_ms
                                  : NG_EST_DEFAULT_FAULT_MS;
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: NAN %u ms", (unsigned)ms);
                ng_nav_set_fault(&nav, NG_NAV_FAULT_NAN, now_ns, ms);
                MsgReply(rcvid, EOK, NULL, 0);
                break;
            }
            case NG_CMD_EST_INF: {
                uint32_t ms = (msg.cmd.arg_ms > 0u)
                                  ? msg.cmd.arg_ms
                                  : NG_EST_DEFAULT_FAULT_MS;
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: INF %u ms", (unsigned)ms);
                ng_nav_set_fault(&nav, NG_NAV_FAULT_INF, now_ns, ms);
                MsgReply(rcvid, EOK, NULL, 0);
                break;
            }
            case NG_CMD_EST_EXTREME: {
                uint32_t ms = (msg.cmd.arg_ms > 0u)
                                  ? msg.cmd.arg_ms
                                  : NG_EST_DEFAULT_FAULT_MS;
                if (g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING, "fault cmd: EXTREME %u ms", (unsigned)ms);
                ng_nav_set_fault(&nav, NG_NAV_FAULT_EXTREME, now_ns, ms);
                MsgReply(rcvid, EOK, NULL, 0);
                break;
            }
            default:
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING, "unknown ipc cmd=%u",
                           (unsigned)msg.cmd.cmd);
                }
                MsgReply(rcvid, ENOSYS, NULL, 0);
                break;
            }
            continue;
        }

        MsgReply(rcvid, ENOSYS, NULL, 0);
    }

    timer_delete(timer_id);
    ConnectDetach(self_coid);
    if (sup_coid >= 0)
        name_close(sup_coid);
    if (rm_fd >= 0)
        close(rm_fd);
    name_detach(attach, 0);

    if (g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_INFO, "estimator exiting cleanly");

    return 0;
}
