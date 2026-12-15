#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 Supervisor Process (supervisor).
 *
 * Spawns and monitors the navigation estimator worker, tracks worker
 * heartbeats against a configurable deadline, reaps exited children via
 * a dedicated waitpid() thread, enforces a bounded restart policy (3 crashes
 * in 60 s -> RECOVERY LOCKOUT), reports worker liveness and restart counts
 * to safety_rm, and handles operator-reset recovery as well as IPC commands
 * for worker restart and CPU stress (cpu_hog).
 */

#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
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
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "ng_config.h"
#include "ng_devctl.h"
#include "ng_ipc.h"
#include "ng_safety_types.h"
#include "restart_policy.h"

extern char **environ;

#define NG_SUP_DEFAULT_EST_PATH   "/tmp/estimator"
#define NG_SUP_DEFAULT_HOG_PATH   "/tmp/cpu_hog"
#define NG_SUP_DEFAULT_DEADLINE   400u
#define NG_SUP_DEFAULT_DELAY      200u
#define NG_SUP_TICK_MS            50u
#define NG_SUP_RM_RETRY_MS        50u
#define NG_SUP_RM_WAIT_MS         3000u
#define NG_RM_RESPAWN_DELAY_MS    100u
#define NG_RM_STALL_POLL_MS       100u
#define NG_RM_STALL_TIMEOUT_MS    200u
#define NG_RM_STALL_MAX_FAILS     3u
#define NG_RM_DEVCTL_TIMEOUT_MS   50u
#define NG_RM_SPAWN_BACKOFF_MAX_MS 5000u
#define NG_RM_SPAWN_LOG_INTERVAL_MS 1000u
#define NG_RM_MAX_RESTARTS        5u
#define NG_EST_NAME_WAIT_MS       50u
#define NG_SUP_EXIT_RING_CAP      16
#define NG_SUP_GUARDIAN_RETRY_MS  1000u
#define NG_RM_ADOPT_GONE_MS       300u
#define NG_SUP_IGNORE_CAP         4u
#define NG_SUP_IGNORE_TTL_NS      NG_MS_TO_NS(5000u)

typedef union {
    struct _pulse pulse;
    ng_ipc_cmd_t  cmd;
    uint16_t      type;
} sup_msg_t;

typedef struct {
    pid_t pid;
    int   status;
    int   valid;
} exit_record_t;

typedef struct {
    int             coid;
    pthread_mutex_t lock;
    exit_record_t   ring[NG_SUP_EXIT_RING_CAP];
    int             head;
} reaper_ctx_t;

static atomic_int     g_stop = 0;
static slog2_buffer_t g_slog = NULL;

static uint64_t monotonic_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

/*
 * Estimators killed by kill_existing_estimator() are orphans from a previous
 * supervisor instance. Their exit must never consume the bounded worker
 * restart budget, so their pids are remembered briefly (main thread only).
 */
typedef struct {
    pid_t    pid;
    uint64_t at_ns;
} ignored_exit_t;

static ignored_exit_t g_ignored_exits[NG_SUP_IGNORE_CAP];
static unsigned       g_ignored_next = 0u;

static void note_ignored_exit(pid_t pid)
{
    if (pid <= 0)
        return;
    g_ignored_exits[g_ignored_next].pid = pid;
    g_ignored_exits[g_ignored_next].at_ns = monotonic_ns();
    g_ignored_next = (g_ignored_next + 1u) % NG_SUP_IGNORE_CAP;
}

static int take_ignored_exit(pid_t pid)
{
    uint64_t now_ns = monotonic_ns();
    for (unsigned i = 0u; i < NG_SUP_IGNORE_CAP; i++) {
        if (g_ignored_exits[i].pid == 0)
            continue;
        if (now_ns >= g_ignored_exits[i].at_ns &&
            (now_ns - g_ignored_exits[i].at_ns) > NG_SUP_IGNORE_TTL_NS) {
            g_ignored_exits[i].pid = 0;
            continue;
        }
        if (g_ignored_exits[i].pid == pid) {
            g_ignored_exits[i].pid = 0;
            return 1;
        }
    }
    return 0;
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
    cfg.buffer_set_name = "navguard_supervisor";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "supervisor";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) != 0)
        g_slog = NULL;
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

static int check_sup_msg_auth(const struct _msg_info *msg_info,
                              const sup_msg_t *msg)
{
    static atomic_int warned_restart = 0;
    static atomic_int warned_stress_on = 0;
    static atomic_int warned_stress_off = 0;
    static atomic_int warned_op_reset = 0;
    static atomic_int warned_rm_crash = 0;
    static atomic_int warned_rm_stall = 0;
    static atomic_int warned_unknown_cmd = 0;
    static atomic_int warned_unknown_msg = 0;

    const char *cmd_name = "UNKNOWN_MSG";
    atomic_int *warned_flag = &warned_unknown_msg;

    if (msg->type == NG_IPC_TYPE) {
        switch (msg->cmd.cmd) {
        case NG_CMD_SUP_RESTART_WORKER:
            cmd_name = "RESTART_WORKER";
            warned_flag = &warned_restart;
            break;
        case NG_CMD_SUP_STRESS_ON:
            cmd_name = "STRESS_ON";
            warned_flag = &warned_stress_on;
            break;
        case NG_CMD_SUP_STRESS_OFF:
            cmd_name = "STRESS_OFF";
            warned_flag = &warned_stress_off;
            break;
        case NG_CMD_SUP_OPERATOR_RESET:
            cmd_name = "OPERATOR_RESET";
            warned_flag = &warned_op_reset;
            break;
        case NG_CMD_SUP_RM_CRASH:
            cmd_name = "RM_CRASH";
            warned_flag = &warned_rm_crash;
            break;
        case NG_CMD_SUP_RM_STALL:
            cmd_name = "RM_STALL";
            warned_flag = &warned_rm_stall;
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
    /*
     * ETIMEDOUT is intentionally excluded: a devctl timeout means safety_rm
     * is stalled/stopped rather than gone, so closing and calling open() on
     * /dev/navguard/control would block on _IO_CONNECT instead of letting
     * stall detection SIGKILL the process.
     */
    return (err == EBADF || err == ENOENT || err == ENXIO ||
            err == ESRCH || err == ECONNRESET || err == EPIPE);
}

/*
 * Bound one /dev/navguard/control devctl with a send+reply timeout so the
 * supervisor's only dispatch thread can never block forever on safety_rm.
 * Return EOK on success or an errno value on failure.
 */
static int rm_devctl(int fd, int dcmd, void *data, size_t nbytes, int *dev_info)
{
    struct sigevent ev;
    SIGEV_UNBLOCK_INIT(&ev);
    uint64_t timeout_ns = NG_MS_TO_NS(NG_RM_DEVCTL_TIMEOUT_MS);
    (void)TimerTimeout(CLOCK_MONOTONIC,
                       _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                       &ev, &timeout_ns, NULL);
    int rc = devctl(fd, dcmd, data, nbytes, dev_info);
    if (rc == -1)
        rc = errno;
    return rc;
}

static pid_t msg_sender_pid(const struct _msg_info *msg_info)
{
    if (msg_info->pid > 0)
        return (pid_t)msg_info->pid;

    struct _client_info info;
    memset(&info, 0, sizeof info);
    if (msg_info->scoid > 0 &&
        ConnectClientInfo(msg_info->scoid, &info, 0) == 0) {
        return (pid_t)info.pid;
    }
    return -1;
}

static void report_worker_to_rm(int *rm_fd, uint8_t alive, uint8_t restarts,
                                pid_t worker_pid)
{
    if (*rm_fd < 0)
        return;

    ng_rm_worker_t w;
    memset(&w, 0, sizeof w);
    w.alive = alive;
    w.restarts_in_window = restarts;
    w.worker_pid = (worker_pid > 0) ? (int32_t)worker_pid : 0;
    int rc = rm_devctl(*rm_fd, NG_DCMD_SET_WORKER, &w, sizeof w, NULL);
    if (rc != EOK && is_rm_disconnect_err(rc)) {
        close(*rm_fd);
        *rm_fd = -1;
    }
}

/*
 * Tell the guardian the supervisor is alive. name_open is retried at most
 * once per second while it fails; the supervisor keeps working with no
 * guardian, and the open is retried again after a send failure.
 */
static void guardian_heartbeat(int *coid, uint64_t now_ns,
                               uint64_t *retry_ns, int *warned)
{
    if (*coid < 0) {
        if (*retry_ns != 0u && now_ns < *retry_ns)
            return;
        *retry_ns = now_ns + NG_MS_TO_NS(NG_SUP_GUARDIAN_RETRY_MS);
        int c = name_open(NG_GUARDIAN_NAME, 0);
        if (c < 0) {
            if (g_slog != NULL && *warned == 0) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "guardian %s unavailable: %s (running without guardian)",
                       NG_GUARDIAN_NAME, strerror(errno));
                *warned = 1;
            }
            return;
        }
        *coid = c;
        *warned = 0;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_INFO,
                   "connected to guardian %s (coid=%d)", NG_GUARDIAN_NAME, c);
        }
    }

    if (MsgSendPulse(*coid, -1, NG_PULSE_GUARDIAN_HB, 0) != 0) {
        int err = errno;
        if (name_close(*coid) != 0 && g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "name_close(guardian coid=%d) failed: %s",
                   *coid, strerror(errno));
        }
        *coid = -1;
        *retry_ns = now_ns + NG_MS_TO_NS(NG_SUP_GUARDIAN_RETRY_MS);
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "guardian heartbeat failed: %s; reopening in %u ms",
                   strerror(err), (unsigned)NG_SUP_GUARDIAN_RETRY_MS);
        }
    }
}

static void drop_privileges(void)
{
    /*
     * Least privilege via procmgr_ability():
     *   Keep:
     *     - PROCMGR_AID_SPAWN: required to posix_spawn estimator and cpu_hog.
     *     - PROCMGR_AID_PUBLIC_CHANNEL: required for name_attach(NG_SUP_NAME).
     *     - PROCMGR_AID_SETUID / PROCMGR_AID_SETGID: kept in case spawned
     *       estimator or child setup requires privilege transitions.
     *   Deny & lock:
     *     - FORK, IO, MEM_LOCK, PRIORITY, CHROOT, REBOOT, POWER.
     *
     * Signaling own/child processes with kill() does not require a separate
     * ability beyond matching/privileged credentials. If the target QNX
     * image restricts procmgr_ability, log a warning and continue.
     */
    int rc = procmgr_ability(0,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_SPAWN,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_PUBLIC_CHANNEL,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_SETUID,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_SETGID,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_FORK,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_IO,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_MEM_LOCK,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK | PROCMGR_AID_MEM_LOCK,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_PRIORITY,
        PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK | PROCMGR_AID_PRIORITY,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_CHROOT,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_REBOOT,
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_POWER,
        PROCMGR_AID_EOL);

    if (rc != 0 && g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "procmgr_ability failed: %s (continuing)", strerror(errno));
    }
}

static void record_exit(reaper_ctx_t *ctx, pid_t pid, int status)
{
    pthread_mutex_lock(&ctx->lock);
    ctx->ring[ctx->head].pid = pid;
    ctx->ring[ctx->head].status = status;
    ctx->ring[ctx->head].valid = 1;
    ctx->head = (ctx->head + 1) % NG_SUP_EXIT_RING_CAP;
    pthread_mutex_unlock(&ctx->lock);
}

static int take_exit_status(reaper_ctx_t *ctx, pid_t pid, int *out_status)
{
    int found = 0;
    pthread_mutex_lock(&ctx->lock);
    for (int i = 0; i < NG_SUP_EXIT_RING_CAP; i++) {
        if (ctx->ring[i].valid && ctx->ring[i].pid == pid) {
            *out_status = ctx->ring[i].status;
            ctx->ring[i].valid = 0;
            found = 1;
            break;
        }
    }
    pthread_mutex_unlock(&ctx->lock);
    return found;
}

static void *reaper_thread(void *arg)
{
    reaper_ctx_t *ctx = (reaper_ctx_t *)arg;
    for (;;) {
        int status = 0;
        pid_t pid = waitpid(-1, &status, 0);
        if (pid > 0) {
            record_exit(ctx, pid, status);
            int pulse_rc = -1;
            int pulse_err = 0;
            for (int attempt = 0; attempt <= 5; attempt++) {
                pulse_rc = MsgSendPulse(ctx->coid, -1, NG_PULSE_CHILD_EXIT, (int)pid);
                if (pulse_rc == 0)
                    break;
                pulse_err = errno;
                if (pulse_err != EAGAIN || attempt == 5)
                    break;
                struct timespec ts = { 0, 1000000L }; /* 1 ms */
                nanosleep(&ts, NULL);
            }
            if (pulse_rc != 0 && g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "reaper MsgSendPulse(CHILD_EXIT, pid=%d) failed: %s",
                       (int)pid, strerror(pulse_err));
            }
            continue;
        }
        if (errno == EINTR) {
            if (atomic_load(&g_stop))
                break;
            continue;
        }
        if (errno == ECHILD) {
            if (atomic_load(&g_stop))
                break;
            struct timespec ts = { 0, 20000000L }; /* 20 ms */
            nanosleep(&ts, NULL);
            continue;
        }
        break;
    }
    return NULL;
}

/*
 * A restarted supervisor inherits any estimator orphaned by the previous
 * instance. It still holds NG_EST_NAME and keeps heartbeating, so a second
 * estimator can only fail name_attach and get charged as a crash. Find the
 * holder through the name service and kill it before spawning our own.
 */
static void kill_existing_estimator(void)
{
    int coid = name_open(NG_EST_NAME, 0);
    if (coid < 0)
        return;

    /* coid is our client connection: ConnectServerInfo gives the pid of
     * the process that owns the name (ConnectClientInfo needs an scoid). */
    struct _server_info info;
    memset(&info, 0, sizeof info);
    if (ConnectServerInfo(0, coid, &info) == coid) {
        pid_t pid = (pid_t)info.pid;
        if (pid > 0 && pid != getpid()) {
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "killing existing %s holder pid=%d before spawn",
                       NG_EST_NAME, (int)pid);
            }
            note_ignored_exit(pid);
            if (kill(pid, SIGKILL) != 0 && g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "kill(%d, SIGKILL) failed: %s",
                       (int)pid, strerror(errno));
            }
        }
    }
    name_close(coid);

    /* Give the name service a moment to release NG_EST_NAME. */
    for (uint32_t waited_ms = 0u; waited_ms < NG_EST_NAME_WAIT_MS;
         waited_ms += 10u) {
        int probe = name_open(NG_EST_NAME, 0);
        if (probe < 0)
            break;
        name_close(probe);
        sleep_ms_interruptible(10u);
        if (atomic_load(&g_stop))
            break;
    }
}

static int spawn_estimator(const char *est_path, pid_t *out_pid)
{
    char *argv_est[] = { (char *)est_path, NULL };
    kill_existing_estimator();
    pid_t pid = -1;
    posix_spawnattr_t attr;
    int attr_init = (posix_spawnattr_init(&attr) == 0);
    if (attr_init) {
        struct sched_param sp;
        memset(&sp, 0, sizeof sp);
        sp.sched_priority = 10;
        short flags = (short)(POSIX_SPAWN_SETSCHEDULER | POSIX_SPAWN_SETSCHEDPARAM);
        int src = posix_spawnattr_setflags(&attr, flags);
        if (src == 0)
            src = posix_spawnattr_setschedpolicy(&attr, SCHED_RR);
        if (src == 0)
            src = posix_spawnattr_setschedparam(&attr, &sp);
        if (src != 0 && g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "posix_spawnattr scheduling setup failed: %s",
                   strerror(src));
        }
    }
    int rc = posix_spawn(&pid, est_path, NULL, attr_init ? &attr : NULL,
                         argv_est, environ);
    if (attr_init)
        posix_spawnattr_destroy(&attr);
    if (rc != 0) {
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "posix_spawn(%s) failed: %s", est_path, strerror(rc));
        }
        return -1;
    }
    *out_pid = pid;
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "spawned estimator %s pid=%d", est_path, (int)pid);
    }
    printf("supervisor: spawned %s pid=%d\n", est_path, (int)pid);
    fflush(stdout);
    return 0;
}

static uint32_t rm_spawn_next_backoff_ms(uint32_t backoff_ms)
{
    uint32_t next = backoff_ms * 2u;
    if (next < backoff_ms || next > NG_RM_SPAWN_BACKOFF_MAX_MS)
        next = NG_RM_SPAWN_BACKOFF_MAX_MS;
    return next;
}

static void log_rm_spawn_failure(uint64_t now_ns, uint64_t *last_log_ns,
                                 const char *rm_path, int err,
                                 uint32_t backoff_ms)
{
    if (g_slog == NULL)
        return;
    if (*last_log_ns != 0u &&
        (now_ns - *last_log_ns) < NG_MS_TO_NS(NG_RM_SPAWN_LOG_INTERVAL_MS)) {
        return;
    }
    slog2f(g_slog, 0, SLOG2_ERROR,
           "posix_spawn(%s) failed: %s; retrying in %u ms",
           rm_path, strerror(err), (unsigned)backoff_ms);
    *last_log_ns = now_ns;
}

static int spawn_safety_rm(const char *rm_path, pid_t *out_pid, int *out_err)
{
    char *argv_rm[] = { (char *)rm_path, NULL };
    pid_t pid = -1;
    int rc = posix_spawn(&pid, rm_path, NULL, NULL, argv_rm, environ);
    if (rc != 0) {
        if (out_err != NULL)
            *out_err = rc;
        return -1;
    }
    *out_pid = pid;
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "spawned safety_rm %s pid=%d", rm_path, (int)pid);
    }
    printf("supervisor: spawned %s pid=%d\n", rm_path, (int)pid);
    fflush(stdout);
    return 0;
}

typedef struct {
    uint64_t timestamps[NG_RM_MAX_RESTARTS];
    uint32_t total_restarts;
} rm_restart_state_t;

static uint32_t rm_restart_prune_and_count(rm_restart_state_t *r, uint64_t now_ns)
{
    uint32_t count = 0u;
    for (size_t i = 0u; i < NG_RM_MAX_RESTARTS; i++) {
        uint64_t ts = r->timestamps[i];
        if (ts == 0u)
            continue;
        if (now_ns < ts || (now_ns - ts) <= NG_RESTART_WINDOW_NS) {
            count++;
        } else {
            r->timestamps[i] = 0u;
        }
    }
    return count;
}

static int rm_restart_record(rm_restart_state_t *r, uint64_t now_ns,
                             uint32_t *out_in_window)
{
    uint32_t count = rm_restart_prune_and_count(r, now_ns);
    if (count >= NG_RM_MAX_RESTARTS) {
        *out_in_window = count;
        return 0;
    }
    for (size_t i = 0u; i < NG_RM_MAX_RESTARTS; i++) {
        if (r->timestamps[i] == 0u) {
            r->timestamps[i] = now_ns;
            break;
        }
    }
    r->total_restarts++;
    *out_in_window = count + 1u;
    return 1;
}

static void log_child_exit(const char *role, pid_t pid, int has_status, int status)
{
    if (g_slog == NULL)
        return;

    if (!has_status) {
        slog2f(g_slog, 0, SLOG2_WARNING, "%s pid=%d exited (status unknown)",
               role, (int)pid);
    } else if (WIFEXITED(status)) {
        slog2f(g_slog, 0, SLOG2_WARNING, "%s pid=%d exited with code %d",
               role, (int)pid, WEXITSTATUS(status));
    } else if (WIFSIGNALED(status)) {
        slog2f(g_slog, 0, SLOG2_WARNING, "%s pid=%d killed by signal %d",
               role, (int)pid, WTERMSIG(status));
    } else {
        slog2f(g_slog, 0, SLOG2_WARNING, "%s pid=%d exited status=0x%x",
               role, (int)pid, (unsigned)status);
    }
}

typedef struct {
    int                *rm_fd;
    int                 rm_owned;
    pid_t              *rm_pid;
    int                *rm_stall_killed;
    int                *rm_stopped;
    int                *rm_has_loop_seq;
    uint32_t           *rm_last_loop_seq;
    uint64_t           *rm_seq_stale_since_ns;
    uint32_t           *rm_poll_fail_streak;
    rm_restart_state_t *rm_restarts;
    int                *rm_pending_respawn;
    int                *rm_restart_capped;
    uint64_t           *rm_respawn_at_ns;
    uint32_t           *rm_spawn_backoff_ms;
    uint64_t           *rm_spawn_log_ns;
    pid_t              *worker_pid;
    uint8_t            *worker_alive;
    uint64_t           *last_hb_ns;
    uint64_t           *worker_spawn_ns;
    int                *stall_killed;
    int                *pending_respawn;
    uint64_t           *respawn_at_ns;
    uint32_t            restart_delay_ms;
    ng_restart_t       *policy;
    int                *reset_pending;
    int                *reset_rcvid;
    pid_t              *hog_pid;
} sup_state_t;

/*
 * One exit path for every reaped child: the CHILD_EXIT pulse and the tick's
 * ring drain both call this, so a lost pulse cannot strand a child.
 */
static void handle_child_exit(sup_state_t *s, pid_t exited_pid,
                              int has_status, int exit_status)
{
    if (*s->hog_pid > 0 && exited_pid == *s->hog_pid) {
        *s->hog_pid = -1;
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_INFO,
                   "cpu_hog pid=%d exited", (int)exited_pid);
        }
        return;
    }

    if (s->rm_owned && *s->rm_pid > 0 && exited_pid == *s->rm_pid) {
        uint64_t now_ns = monotonic_ns();
        *s->rm_pid = -1;
        *s->rm_stall_killed = 0;
        *s->rm_stopped = 0;
        *s->rm_has_loop_seq = 0;
        *s->rm_last_loop_seq = 0u;
        *s->rm_seq_stale_since_ns = 0u;
        *s->rm_poll_fail_streak = 0u;
        *s->rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
        *s->rm_spawn_log_ns = 0u;
        if (*s->rm_fd >= 0) {
            close(*s->rm_fd);
            *s->rm_fd = -1;
        }
        log_child_exit("safety_rm", exited_pid, has_status, exit_status);

        if (!atomic_load(&g_stop)) {
            uint32_t rm_in_win = 0u;
            if (rm_restart_record(s->rm_restarts, now_ns, &rm_in_win)) {
                *s->rm_pending_respawn = 1;
                *s->rm_respawn_at_ns =
                    now_ns + NG_MS_TO_NS(NG_RM_RESPAWN_DELAY_MS);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_INFO,
                           "scheduling safety_rm respawn in %u ms "
                           "(rm_restarts_60s=%u total=%u)",
                           (unsigned)NG_RM_RESPAWN_DELAY_MS,
                           (unsigned)rm_in_win,
                           (unsigned)s->rm_restarts->total_restarts);
                }
            } else {
                *s->rm_pending_respawn = 0;
                *s->rm_restart_capped = 1;
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_ERROR,
                           "safety_rm restart cap (%u per 60 s) reached "
                           "(total=%u); stopping respawn (outputs are absent, "
                           "flight controller must treat silence as failsafe)",
                           (unsigned)NG_RM_MAX_RESTARTS,
                           (unsigned)s->rm_restarts->total_restarts);
                }
            }
        }
        return;
    }

    if (*s->worker_pid > 0 && exited_pid == *s->worker_pid) {
        uint64_t now_ns = monotonic_ns();
        if (take_ignored_exit(exited_pid)) {
            /*
             * Orphaned estimator killed by kill_existing_estimator(): drop
             * it and respawn without charging the restart policy.
             */
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_INFO,
                       "orphaned estimator pid=%d reaped; restart budget not charged",
                       (int)exited_pid);
            }
            *s->worker_pid = -1;
            *s->worker_alive = 0u;
            *s->last_hb_ns = 0u;
            *s->worker_spawn_ns = 0u;
            *s->stall_killed = 0;
            report_worker_to_rm(s->rm_fd, 0u,
                                ng_restart_count(s->policy, now_ns), -1);
            if (!atomic_load(&g_stop)) {
                *s->pending_respawn = 1;
                *s->respawn_at_ns = now_ns + NG_MS_TO_NS(s->restart_delay_ms);
            }
            return;
        }
        *s->worker_pid = -1;
        *s->worker_alive = 0u;
        *s->last_hb_ns = 0u;
        *s->worker_spawn_ns = 0u;
        *s->stall_killed = 0;

        report_worker_to_rm(s->rm_fd, 0u,
                            ng_restart_count(s->policy, now_ns), -1);
        log_child_exit("worker", exited_pid, has_status, exit_status);

        if (!atomic_load(&g_stop)) {
            if (*s->reset_pending) {
                MsgReply(*s->reset_rcvid, EAGAIN, NULL, 0);
                *s->reset_pending = 0;
                *s->reset_rcvid = -1;
            }
            if (ng_restart_request(s->policy, now_ns)) {
                *s->pending_respawn = 1;
                *s->respawn_at_ns = now_ns + NG_MS_TO_NS(s->restart_delay_ms);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_INFO,
                           "scheduling worker respawn in %u ms (restarts=%u)",
                           (unsigned)s->restart_delay_ms,
                           (unsigned)ng_restart_count(s->policy, now_ns));
                }
            } else if (ng_restart_allow_quarantine(s->policy)) {
                *s->pending_respawn = 1;
                *s->respawn_at_ns = now_ns + NG_MS_TO_NS(s->restart_delay_ms);
                report_worker_to_rm(s->rm_fd, 0u,
                                    ng_restart_count(s->policy, now_ns), -1);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_ERROR,
                           "RECOVERY LOCKOUT after %d restarts in window; "
                           "scheduling single quarantine respawn in %u ms",
                           NG_MAX_RESTARTS, (unsigned)s->restart_delay_ms);
                }
            } else {
                *s->pending_respawn = 0;
                report_worker_to_rm(s->rm_fd, 0u,
                                    ng_restart_count(s->policy, now_ns), -1);
                if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_ERROR,
                           "RECOVERY LOCKOUT: quarantine worker exited, "
                           "waiting for operator reset");
                }
            }
        }
    }
}

static void drain_exit_status(reaper_ctx_t *ctx, sup_state_t *s, pid_t pid)
{
    int status = 0;
    if (pid > 0 && take_exit_status(ctx, pid, &status))
        handle_child_exit(s, pid, 1, status);
}

static int try_operator_reset(int *rm_fd, ng_restart_t *policy,
                              uint8_t worker_alive, pid_t worker_pid,
                              uint64_t now_ns)
{
    uint8_t prev_restarts = ng_restart_count(policy, now_ns);
    report_worker_to_rm(rm_fd, worker_alive, 0u, worker_pid);
    if (*rm_fd < 0)
        *rm_fd = open(NG_RM_PATH, O_RDWR);
    int rc = (*rm_fd >= 0)
        ? rm_devctl(*rm_fd, NG_DCMD_OPERATOR_RESET, NULL, 0, NULL)
        : EAGAIN;
    if (rc != EOK && is_rm_disconnect_err(rc)) {
        close(*rm_fd);
        *rm_fd = -1;
    }
    if (rc == EOK || rc == EALREADY) {
        ng_restart_operator_reset(policy);
        report_worker_to_rm(rm_fd, worker_alive, 0u, worker_pid);
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_INFO,
                   "operator reset -> safety_rm %s (%s)",
                   (rc == EOK) ? "EOK" : "EALREADY",
                   (rc == EOK) ? "accepted" : "not in lockout");
        }
        return EOK;
    }
    report_worker_to_rm(rm_fd, worker_alive, prev_restarts, worker_pid);
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "operator reset -> safety_rm refused (%s)",
               strerror(rc));
    }
    return EAGAIN;
}

static void usage(const char *prog)
{
    fprintf(stderr,
            "usage: %s [-e path_to_estimator] [-r path_to_safety_rm] "
            "[-d hb_deadline_ms] [-R restart_delay_ms] [-H path_to_cpu_hog]\n",
            prog);
}

int main(int argc, char **argv)
{
    const char *est_path = NG_SUP_DEFAULT_EST_PATH;
    const char *rm_path = NG_RM_EXE_PATH;
    const char *hog_path = NG_SUP_DEFAULT_HOG_PATH;
    uint32_t hb_deadline_ms = NG_SUP_DEFAULT_DEADLINE;
    uint32_t restart_delay_ms = NG_SUP_DEFAULT_DELAY;

    int opt;
    while ((opt = getopt(argc, argv, "e:r:d:R:H:")) != -1) {
        switch (opt) {
        case 'e':
            est_path = optarg;
            break;
        case 'r':
            rm_path = optarg;
            break;
        case 'H':
            hog_path = optarg;
            break;
        case 'd': {
            long v = strtol(optarg, NULL, 10);
            if (v <= 0 || v > 60000) {
                fprintf(stderr, "invalid hb_deadline_ms: %s\n", optarg);
                return 1;
            }
            hb_deadline_ms = (uint32_t)v;
            break;
        }
        case 'R': {
            long v = strtol(optarg, NULL, 10);
            if (v < 0 || v > 60000) {
                fprintf(stderr, "invalid restart_delay_ms: %s\n", optarg);
                return 1;
            }
            restart_delay_ms = (uint32_t)v;
            break;
        }
        default:
            usage(argv[0]);
            return 1;
        }
    }

    init_slog2();
    if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_INFO,
               "starting est=%s rm=%s hog=%s hb_deadline_ms=%u restart_delay_ms=%u",
               est_path, rm_path, hog_path, (unsigned)hb_deadline_ms,
               (unsigned)restart_delay_ms);
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    if (sigaction(SIGTERM, &sa, NULL) != 0) {
        fprintf(stderr, "sigaction(SIGTERM): %s\n", strerror(errno));
        return 1;
    }
    if (sigaction(SIGINT, &sa, NULL) != 0) {
        fprintf(stderr, "sigaction(SIGINT): %s\n", strerror(errno));
        return 1;
    }

    name_attach_t *attach = name_attach(NULL, NG_SUP_NAME, 0);
    if (attach == NULL) {
        perror("name_attach");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "name_attach(%s) failed: %s", NG_SUP_NAME, strerror(errno));
        }
        return 1;
    }

    /*
     * Check if /dev/navguard/control already exists (started by hand).
     * If not, spawn safety_rm and wait up to 3 s for /dev/navguard/control.
     */
    int rm_fd = open(NG_RM_PATH, O_RDWR);
    pid_t rm_pid = -1;
    int rm_owned = 0;
    int rm_spawn_errno = 0;
    if (rm_fd >= 0) {
        rm_owned = 0;
        /*
         * A previous supervisor died but its safety_rm survived. Adopt it:
         * learn its pid from GET_STATUS so stall detection can kill it, and
         * take ownership (spawning a new one) only when it really goes away.
         */
        ng_rm_status_t adopted;
        memset(&adopted, 0, sizeof adopted);
        int st_rc = rm_devctl(rm_fd, NG_DCMD_GET_STATUS,
                              &adopted, sizeof adopted, NULL);
        if (st_rc == EOK && adopted.pid > 0) {
            rm_pid = (pid_t)adopted.pid;
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_INFO,
                       "%s already exists; adopting safety_rm pid=%d (not owned)",
                       NG_RM_PATH, (int)rm_pid);
            }
        } else if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_INFO,
                   "%s already exists; monitoring external safety_rm "
                   "(pid unknown: %s)", NG_RM_PATH,
                   (st_rc == EOK) ? "GET_STATUS pid=0" : strerror(st_rc));
        }
    } else {
        rm_owned = 1;
        int spawn_err = 0;
        if (spawn_safety_rm(rm_path, &rm_pid, &spawn_err) == 0) {
            uint64_t wait_deadline_ns = monotonic_ns() + NG_MS_TO_NS(NG_SUP_RM_WAIT_MS);
            while (!atomic_load(&g_stop) && rm_fd < 0) {
                rm_fd = open(NG_RM_PATH, O_RDWR);
                if (rm_fd >= 0)
                    break;
                if (monotonic_ns() >= wait_deadline_ns)
                    break;
                sleep_ms_interruptible(NG_SUP_RM_RETRY_MS);
            }
            if (rm_fd < 0 && !atomic_load(&g_stop) && g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_ERROR,
                       "%s did not appear within %u ms after spawning safety_rm pid=%d",
                       NG_RM_PATH, (unsigned)NG_SUP_RM_WAIT_MS, (int)rm_pid);
            }
        }
        if (rm_pid <= 0 && spawn_err != 0)
            rm_spawn_errno = spawn_err;
    }

    if (atomic_load(&g_stop)) {
        if (rm_fd >= 0)
            close(rm_fd);
        name_detach(attach, 0);
        return 0;
    }

    int self_coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid,
                                  _NTO_SIDE_CHANNEL, 0);
    int reaper_coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid,
                                    _NTO_SIDE_CHANNEL, 0);
    if (self_coid == -1 || reaper_coid == -1) {
        perror("ConnectAttach");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "ConnectAttach failed: %s", strerror(errno));
        }
        if (self_coid != -1)
            ConnectDetach(self_coid);
        if (reaper_coid != -1)
            ConnectDetach(reaper_coid);
        close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    struct sigevent ev;
    SIGEV_PULSE_INIT(&ev, self_coid, -1, NG_PULSE_TICK, 0);
    timer_t timer_id;
    if (timer_create(CLOCK_MONOTONIC, &ev, &timer_id) != 0) {
        perror("timer_create");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "timer_create failed: %s", strerror(errno));
        }
        ConnectDetach(reaper_coid);
        ConnectDetach(self_coid);
        close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    struct itimerspec its;
    its.it_value.tv_sec = 0;
    its.it_value.tv_nsec = (long)NG_MS_TO_NS(NG_SUP_TICK_MS);
    its.it_interval = its.it_value;
    if (timer_settime(timer_id, 0, &its, NULL) != 0) {
        perror("timer_settime");
        if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "timer_settime failed: %s", strerror(errno));
        }
        timer_delete(timer_id);
        ConnectDetach(reaper_coid);
        ConnectDetach(self_coid);
        close(rm_fd);
        name_detach(attach, 0);
        return 1;
    }

    /*
     * Raise main dispatch thread and reaper thread to SCHED_FIFO
     * NG_SUPERVISOR_PRIO before drop_privileges() locks PROCMGR_AID_PRIORITY.
     */
    {
        struct sched_param sp;
        memset(&sp, 0, sizeof sp);
        sp.sched_priority = NG_SUPERVISOR_PRIO;
        int s_rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
        if (s_rc == 0) {
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_INFO,
                       "main thread scheduling set to SCHED_FIFO prio=%d",
                       NG_SUPERVISOR_PRIO);
            }
        } else if (g_slog != NULL) {
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "pthread_setschedparam(SCHED_FIFO, %d) failed: %s (continuing)",
                   NG_SUPERVISOR_PRIO, strerror(s_rc));
        }
    }

    reaper_ctx_t reaper;
    memset(&reaper, 0, sizeof reaper);
    reaper.coid = reaper_coid;
    pthread_mutex_init(&reaper.lock, NULL);

    pthread_t reaper_tid;
    {
        int created = 0;
        pthread_attr_t rattr;
        if (pthread_attr_init(&rattr) == 0) {
            struct sched_param rsp;
            memset(&rsp, 0, sizeof rsp);
            rsp.sched_priority = NG_SUPERVISOR_PRIO;
            int r_rc = pthread_attr_setinheritsched(&rattr, PTHREAD_EXPLICIT_SCHED);
            if (r_rc == 0)
                r_rc = pthread_attr_setschedpolicy(&rattr, SCHED_FIFO);
            if (r_rc == 0)
                r_rc = pthread_attr_setschedparam(&rattr, &rsp);
            if (r_rc == 0) {
                int c_rc = pthread_create(&reaper_tid, &rattr, reaper_thread, &reaper);
                if (c_rc == 0) {
                    created = 1;
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_INFO,
                               "reaper thread scheduling set to SCHED_FIFO prio=%d",
                               NG_SUPERVISOR_PRIO);
                    }
                } else if (g_slog != NULL) {
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "pthread_create(reaper, SCHED_FIFO, %d) failed: %s "
                           "(retrying default scheduling)",
                           NG_SUPERVISOR_PRIO, strerror(c_rc));
                }
            } else if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "reaper pthread_attr scheduling setup failed: %s "
                       "(retrying default scheduling)",
                       strerror(r_rc));
            }
            pthread_attr_destroy(&rattr);
        }
        if (!created && pthread_create(&reaper_tid, NULL, reaper_thread, &reaper) != 0) {
            perror("pthread_create");
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_ERROR, "pthread_create(reaper) failed");
            }
            pthread_mutex_destroy(&reaper.lock);
            timer_delete(timer_id);
            ConnectDetach(reaper_coid);
            ConnectDetach(self_coid);
            close(rm_fd);
            name_detach(attach, 0);
            return 1;
        }
    }

    drop_privileges();

    ng_restart_t policy;
    ng_restart_operator_reset(&policy);

    const uint64_t hb_deadline_ns = NG_MS_TO_NS(hb_deadline_ms);
    const uint64_t startup_grace_ns = NG_MS_TO_NS(NG_WORKER_STARTUP_GRACE_MS);
    pid_t worker_pid = -1;
    pid_t hog_pid = -1;
    uint8_t worker_alive = 0u;
    uint64_t last_hb_ns = 0u;
    uint64_t worker_spawn_ns = 0u;
    int stall_killed = 0;
    int pending_respawn = 0;
    uint64_t respawn_at_ns = 0u;
    int reset_pending = 0;
    int reset_rcvid = -1;
    uint64_t reset_deadline_ns = 0u;

    rm_restart_state_t rm_restarts;
    memset(&rm_restarts, 0, sizeof rm_restarts);
    int rm_stall_killed = 0;
    int rm_stopped = 0;
    int rm_pending_respawn = 0;
    int rm_restart_capped = 0;
    uint64_t rm_respawn_at_ns = 0u;
    uint64_t last_rm_poll_ns = 0u;
    uint32_t rm_last_loop_seq = 0u;
    int rm_has_loop_seq = 0;
    uint64_t rm_seq_stale_since_ns = 0u;
    uint32_t rm_poll_fail_streak = 0u;
    uint32_t rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
    uint64_t rm_spawn_log_ns = 0u;
    uint64_t rm_gone_since_ns = 0u;

    int guardian_coid = -1;
    uint64_t guardian_open_retry_ns = 0u;
    int guardian_warned = 0;

    if (rm_owned && rm_pid <= 0) {
        uint64_t now_ns = monotonic_ns();
        rm_pending_respawn = 1;
        rm_respawn_at_ns = now_ns + NG_MS_TO_NS(rm_spawn_backoff_ms);
        if (rm_spawn_errno != 0) {
            log_rm_spawn_failure(now_ns, &rm_spawn_log_ns, rm_path,
                                 rm_spawn_errno, rm_spawn_backoff_ms);
            rm_spawn_backoff_ms =
                rm_spawn_next_backoff_ms(rm_spawn_backoff_ms);
        }
    }

    if (spawn_estimator(est_path, &worker_pid) == 0) {
        worker_alive = 1u;
        last_hb_ns = 0u;
        worker_spawn_ns = monotonic_ns();
        report_worker_to_rm(&rm_fd, worker_alive,
                            ng_restart_count(&policy, worker_spawn_ns),
                            worker_pid);
    } else {
        pending_respawn = 1;
        respawn_at_ns = monotonic_ns() + NG_MS_TO_NS(restart_delay_ms);
    }

    sup_state_t state;
    state.rm_fd = &rm_fd;
    state.rm_owned = rm_owned;
    state.rm_pid = &rm_pid;
    state.rm_stall_killed = &rm_stall_killed;
    state.rm_stopped = &rm_stopped;
    state.rm_has_loop_seq = &rm_has_loop_seq;
    state.rm_last_loop_seq = &rm_last_loop_seq;
    state.rm_seq_stale_since_ns = &rm_seq_stale_since_ns;
    state.rm_poll_fail_streak = &rm_poll_fail_streak;
    state.rm_restarts = &rm_restarts;
    state.rm_pending_respawn = &rm_pending_respawn;
    state.rm_restart_capped = &rm_restart_capped;
    state.rm_respawn_at_ns = &rm_respawn_at_ns;
    state.rm_spawn_backoff_ms = &rm_spawn_backoff_ms;
    state.rm_spawn_log_ns = &rm_spawn_log_ns;
    state.worker_pid = &worker_pid;
    state.worker_alive = &worker_alive;
    state.last_hb_ns = &last_hb_ns;
    state.worker_spawn_ns = &worker_spawn_ns;
    state.stall_killed = &stall_killed;
    state.pending_respawn = &pending_respawn;
    state.respawn_at_ns = &respawn_at_ns;
    state.restart_delay_ms = restart_delay_ms;
    state.policy = &policy;
    state.reset_pending = &reset_pending;
    state.reset_rcvid = &reset_rcvid;
    state.hog_pid = &hog_pid;

    printf("supervisor: name=%s est=%s hb_deadline_ms=%u restart_delay_ms=%u\n",
           NG_SUP_NAME, est_path, (unsigned)hb_deadline_ms,
           (unsigned)restart_delay_ms);
    fflush(stdout);

    while (!atomic_load(&g_stop)) {
        sup_msg_t msg;
        struct _msg_info msg_info;
        memset(&msg_info, 0, sizeof msg_info);
        int rcvid = MsgReceive(attach->chid, &msg, sizeof msg, &msg_info);
        if (rcvid == -1) {
            if (errno == EINTR)
                continue;
            if (g_slog != NULL) {
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "MsgReceive failed: %s", strerror(errno));
            }
            break;
        }

        if (rcvid == 0) {
            if (msg.pulse.code == NG_PULSE_HEARTBEAT) {
                /* MsgReceive does not fill _msg_info for pulses; the
                 * sender is identified by the pulse's scoid. */
                struct _msg_info pulse_info;
                memset(&pulse_info, 0, sizeof pulse_info);
                pulse_info.scoid = msg.pulse.scoid;
                pid_t hb_pid = msg_sender_pid(&pulse_info);
                if (worker_alive && worker_pid > 0 && hb_pid == worker_pid) {
                    last_hb_ns = monotonic_ns();
                    if (reset_pending) {
                        uint64_t now_ns = monotonic_ns();
                        int rc = try_operator_reset(&rm_fd, &policy,
                                                    worker_alive, worker_pid,
                                                    now_ns);
                        MsgReply(reset_rcvid, rc, NULL, 0);
                        reset_pending = 0;
                        reset_rcvid = -1;
                    }
                }
            } else if (msg.pulse.code == NG_PULSE_TICK) {
                uint64_t now_ns = monotonic_ns();

                guardian_heartbeat(&guardian_coid, now_ns,
                                   &guardian_open_retry_ns, &guardian_warned);

                /*
                 * The reaper may have failed to deliver CHILD_EXIT (for
                 * example EAGAIN with a full channel queue). Drain its ring
                 * so an exit pulse is only a wake-up, never the sole path.
                 */
                drain_exit_status(&reaper, &state, worker_pid);
                drain_exit_status(&reaper, &state, rm_pid);
                drain_exit_status(&reaper, &state, hog_pid);

                if (worker_alive && !stall_killed) {
                    int expired = (last_hb_ns != 0u)
                        ? ng_hb_expired(last_hb_ns, now_ns, hb_deadline_ns)
                        : ng_hb_expired(worker_spawn_ns, now_ns, startup_grace_ns);
                    if (expired) {
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "stalled worker pid=%d (%s expired), sending SIGKILL",
                                   (int)worker_pid,
                                   (last_hb_ns != 0u) ? "hb" : "startup grace");
                        }
                        kill(worker_pid, SIGKILL);
                        stall_killed = 1;
                    }
                }

                if (pending_respawn && !worker_alive && now_ns >= respawn_at_ns) {
                    pending_respawn = 0;
                    if (spawn_estimator(est_path, &worker_pid) == 0) {
                        worker_alive = 1u;
                        last_hb_ns = 0u;
                        worker_spawn_ns = monotonic_ns();
                        stall_killed = 0;
                    } else {
                        pending_respawn = 1;
                        respawn_at_ns = now_ns + NG_MS_TO_NS(restart_delay_ms);
                    }
                }

                /*
                 * The restart cap is not a one-way latch: once every exit has
                 * aged out of the window, re-arm and try again so a fixed
                 * safety_rm can come back without restarting the supervisor.
                 */
                if (rm_owned && rm_restart_capped && rm_pid <= 0 &&
                    rm_restart_prune_and_count(&rm_restarts, now_ns) == 0u) {
                    rm_restart_capped = 0;
                    rm_pending_respawn = 1;
                    rm_respawn_at_ns =
                        now_ns + NG_MS_TO_NS(NG_RM_RESPAWN_DELAY_MS);
                    rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
                    rm_spawn_log_ns = 0u;
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_INFO,
                               "safety_rm restart window drained; "
                               "re-arming respawn");
                    }
                }

                if (rm_owned && rm_pending_respawn && rm_pid <= 0 &&
                    !rm_restart_capped && now_ns >= rm_respawn_at_ns) {
                    rm_pending_respawn = 0;
                    int spawn_err = 0;
                    if (spawn_safety_rm(rm_path, &rm_pid, &spawn_err) == 0) {
                        rm_stall_killed = 0;
                        rm_stopped = 0;
                        rm_has_loop_seq = 0;
                        rm_seq_stale_since_ns = 0u;
                        rm_poll_fail_streak = 0u;
                        rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
                        rm_spawn_log_ns = 0u;
                        if (rm_fd < 0)
                            rm_fd = open(NG_RM_PATH, O_RDWR);
                    } else {
                        log_rm_spawn_failure(now_ns, &rm_spawn_log_ns,
                                             rm_path, spawn_err,
                                             rm_spawn_backoff_ms);
                        rm_pending_respawn = 1;
                        rm_respawn_at_ns =
                            now_ns + NG_MS_TO_NS(rm_spawn_backoff_ms);
                        rm_spawn_backoff_ms =
                            rm_spawn_next_backoff_ms(rm_spawn_backoff_ms);
                    }
                }

                int rm_stalled = 0;
                int rm_poll_timed_out = 0;
                const char *rm_stall_why = "loop_seq unchanged";
                if (last_rm_poll_ns == 0u ||
                    (now_ns - last_rm_poll_ns) >= NG_MS_TO_NS(NG_RM_STALL_POLL_MS)) {
                    last_rm_poll_ns = now_ns;
                    if (rm_fd < 0 && !rm_stopped && !rm_stall_killed)
                        rm_fd = open(NG_RM_PATH, O_RDWR);
                    if (rm_fd >= 0) {
                        ng_rm_status_t rm_st;
                        int st_rc = rm_devctl(rm_fd, NG_DCMD_GET_STATUS,
                                              &rm_st, sizeof rm_st, NULL);
                        if (st_rc != EOK) {
                            if (is_rm_disconnect_err(st_rc)) {
                                close(rm_fd);
                                rm_fd = -1;
                            }
                            if (st_rc == ETIMEDOUT)
                                rm_poll_timed_out = 1;
                            rm_poll_fail_streak++;
                            uint64_t check_ns = monotonic_ns();
                            if (rm_poll_fail_streak >= NG_RM_STALL_MAX_FAILS ||
                                (rm_has_loop_seq &&
                                 check_ns >= rm_seq_stale_since_ns &&
                                 (check_ns - rm_seq_stale_since_ns) >=
                                 NG_MS_TO_NS(NG_RM_STALL_TIMEOUT_MS))) {
                                rm_stalled = 1;
                                rm_stall_why = (st_rc == ETIMEDOUT)
                                    ? "poll timeout"
                                    : "GET_STATUS failed";
                            }
                        } else {
                            rm_poll_fail_streak = 0u;
                            rm_stopped = 0;
                            if (!rm_owned && rm_pid <= 0 && rm_st.pid > 0) {
                                rm_pid = (pid_t)rm_st.pid;
                                if (g_slog != NULL) {
                                    slog2f(g_slog, 0, SLOG2_INFO,
                                           "adopted safety_rm pid=%d from GET_STATUS",
                                           (int)rm_pid);
                                }
                            }
                            if (!rm_has_loop_seq ||
                                rm_st.loop_seq != rm_last_loop_seq) {
                                rm_last_loop_seq = rm_st.loop_seq;
                                rm_has_loop_seq = 1;
                                rm_seq_stale_since_ns = now_ns;
                            } else if ((now_ns - rm_seq_stale_since_ns) >=
                                       NG_MS_TO_NS(NG_RM_STALL_TIMEOUT_MS)) {
                                rm_stalled = 1;
                            }
                        }
                    } else if (rm_stopped && rm_pid > 0) {
                        rm_poll_timed_out = 1;
                        rm_poll_fail_streak++;
                        if (rm_poll_fail_streak >= NG_RM_STALL_MAX_FAILS ||
                            (rm_has_loop_seq &&
                             now_ns >= rm_seq_stale_since_ns &&
                             (now_ns - rm_seq_stale_since_ns) >=
                             NG_MS_TO_NS(NG_RM_STALL_TIMEOUT_MS))) {
                            rm_stalled = 1;
                            rm_stall_why = "poll timeout";
                        }
                    }
                }
                if (rm_stalled && rm_pid > 0 && !rm_stall_killed) {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "stalled safety_rm pid=%d (%s, loop_seq=%u), "
                               "sending SIGKILL",
                               (int)rm_pid, rm_stall_why,
                               (unsigned)rm_last_loop_seq);
                    }
                    if (kill(rm_pid, SIGKILL) != 0 && g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "kill(%d, SIGKILL) failed: %s",
                               (int)rm_pid, strerror(errno));
                    }
                    rm_stall_killed = 1;
                }

                /*
                 * An adopted safety_rm is not our child, so waitpid() will
                 * never report it. Once it is persistently gone (300 ms of
                 * disconnected devctl or a kill), take ownership and spawn
                 * our own.
                 */
                if (!rm_owned) {
                    int rm_gone = 0;
                    if (rm_fd < 0) {
                        rm_gone = 1;
                    } else if (rm_pid > 0 &&
                               kill(rm_pid, 0) != 0 && errno == ESRCH) {
                        rm_gone = 1;
                    }
                    if (rm_gone && rm_gone_since_ns == 0u)
                        rm_gone_since_ns = now_ns;
                    else if (!rm_gone)
                        rm_gone_since_ns = 0u;

                    if (rm_gone_since_ns != 0u &&
                        (now_ns - rm_gone_since_ns) >=
                            NG_MS_TO_NS(NG_RM_ADOPT_GONE_MS)) {
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "adopted safety_rm pid=%d is gone; taking "
                                   "ownership and respawning",
                                   (int)rm_pid);
                        }
                        rm_owned = 1;
                        state.rm_owned = 1;
                        rm_pid = -1;
                        rm_stall_killed = 0;
                        rm_stopped = 0;
                        rm_has_loop_seq = 0;
                        rm_seq_stale_since_ns = 0u;
                        rm_poll_fail_streak = 0u;
                        rm_gone_since_ns = 0u;
                        memset(&rm_restarts, 0, sizeof rm_restarts);
                        if (rm_fd >= 0) {
                            close(rm_fd);
                            rm_fd = -1;
                        }
                        rm_restart_capped = 0;
                        rm_pending_respawn = 1;
                        rm_respawn_at_ns =
                            now_ns + NG_MS_TO_NS(NG_RM_RESPAWN_DELAY_MS);
                        rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
                        rm_spawn_log_ns = 0u;
                    }
                }

                if (rm_fd < 0 && !rm_stopped && !rm_stall_killed)
                    rm_fd = open(NG_RM_PATH, O_RDWR);

                if (rm_fd >= 0 && !rm_stopped && !rm_stall_killed &&
                    !rm_poll_timed_out) {
                    report_worker_to_rm(&rm_fd, worker_alive,
                                        ng_restart_count(&policy, now_ns),
                                        worker_pid);
                }

                if (reset_pending) {
                    if (last_hb_ns != 0u) {
                        int rc = try_operator_reset(&rm_fd, &policy,
                                                    worker_alive, worker_pid,
                                                    now_ns);
                        MsgReply(reset_rcvid, rc, NULL, 0);
                        reset_pending = 0;
                        reset_rcvid = -1;
                    } else if (now_ns >= reset_deadline_ns) {
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "operator reset deadline expired with no worker heartbeat -> EAGAIN");
                        }
                        MsgReply(reset_rcvid, EAGAIN, NULL, 0);
                        reset_pending = 0;
                        reset_rcvid = -1;
                    }
                }
            } else if (msg.pulse.code == NG_PULSE_CHILD_EXIT) {
                pid_t exited_pid = (pid_t)msg.pulse.value.sival_int;
                int exit_status = 0;
                int has_status = take_exit_status(&reaper, exited_pid, &exit_status);

                handle_child_exit(&state, exited_pid, has_status, exit_status);
            } else if (msg.pulse.code == _PULSE_CODE_DISCONNECT) {
                ConnectDetach(msg.pulse.scoid);
            } else if (msg.pulse.code == _PULSE_CODE_UNBLOCK) {
                int unblock_rcvid = (int)msg.pulse.value.sival_int;
                if (reset_pending && unblock_rcvid == reset_rcvid) {
                    reset_pending = 0;
                    reset_rcvid = -1;
                }
                MsgError(unblock_rcvid, EINTR);
            }
            continue;
        }

        if (msg.type == _IO_CONNECT) {
            MsgReply(rcvid, EOK, NULL, 0);
            continue;
        }

        if (check_sup_msg_auth(&msg_info, &msg) != EOK) {
            MsgError(rcvid, EPERM);
            continue;
        }

        if (msg.type == NG_IPC_TYPE) {
            switch (msg.cmd.cmd) {
            case NG_CMD_SUP_RESTART_WORKER:
                if (!worker_alive || worker_pid <= 0 || policy.locked) {
                    MsgReply(rcvid, EAGAIN, NULL, 0);
                } else {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "cmd RESTART_WORKER: sending SIGKILL to pid=%d",
                               (int)worker_pid);
                    }
                    kill(worker_pid, SIGKILL);
                    MsgReply(rcvid, EOK, NULL, 0);
                }
                break;

            case NG_CMD_SUP_STRESS_ON:
                if (hog_pid <= 0) {
                    char *argv_hog[] = { (char *)hog_path, "-t", "4", NULL };
                    pid_t p = -1;
                    int rc = posix_spawn(&p, hog_path, NULL, NULL,
                                         argv_hog, environ);
                    if (rc == 0) {
                        hog_pid = p;
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_INFO,
                                   "stress ON: spawned %s pid=%d",
                                   hog_path, (int)p);
                        }
                    } else if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "stress ON: posix_spawn(%s) failed: %s",
                               hog_path, strerror(rc));
                    }
                }
                MsgReply(rcvid, EOK, NULL, 0);
                break;

            case NG_CMD_SUP_STRESS_OFF:
                if (hog_pid > 0) {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_INFO,
                               "stress OFF: sending SIGTERM to cpu_hog pid=%d",
                               (int)hog_pid);
                    }
                    kill(hog_pid, SIGTERM);
                }
                MsgReply(rcvid, EOK, NULL, 0);
                break;

            case NG_CMD_SUP_OPERATOR_RESET:
                if (reset_pending) {
                    MsgReply(rcvid, EAGAIN, NULL, 0);
                } else if (worker_alive) {
                    uint64_t now_ns = monotonic_ns();
                    int rc = try_operator_reset(&rm_fd, &policy,
                                                worker_alive, worker_pid,
                                                now_ns);
                    if (rc == EOK)
                        pending_respawn = 0;
                    MsgReply(rcvid, rc, NULL, 0);
                } else {
                    pending_respawn = 0;
                    if (spawn_estimator(est_path, &worker_pid) == 0) {
                        worker_alive = 1u;
                        last_hb_ns = 0u;
                        worker_spawn_ns = monotonic_ns();
                        stall_killed = 0;
                        report_worker_to_rm(&rm_fd, worker_alive,
                                            ng_restart_count(&policy, worker_spawn_ns),
                                            worker_pid);
                        reset_pending = 1;
                        reset_rcvid = rcvid;
                        reset_deadline_ns = worker_spawn_ns + NG_MS_TO_NS(1000u);
                    } else {
                        MsgReply(rcvid, EAGAIN, NULL, 0);
                    }
                }
                break;

            case NG_CMD_SUP_RM_CRASH:
                if (rm_pid > 0) {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "cmd RM_CRASH: sending SIGKILL to %ssafety_rm pid=%d",
                               rm_owned ? "" : "adopted ", (int)rm_pid);
                    }
                    kill(rm_pid, SIGKILL);
                    MsgReply(rcvid, EOK, NULL, 0);
                } else if (rm_owned && rm_restart_capped) {
                    /*
                     * Explicit re-arm: clear the window so the operator can
                     * bring safety_rm back after fixing the cause.
                     */
                    memset(&rm_restarts, 0, sizeof rm_restarts);
                    rm_restart_capped = 0;
                    rm_pending_respawn = 1;
                    rm_respawn_at_ns = monotonic_ns() +
                                       NG_MS_TO_NS(NG_RM_RESPAWN_DELAY_MS);
                    rm_poll_fail_streak = 0u;
                    rm_spawn_backoff_ms = NG_RM_RESPAWN_DELAY_MS;
                    rm_spawn_log_ns = 0u;
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "cmd RM_CRASH while capped: re-arming safety_rm "
                               "restart budget");
                    }
                    MsgReply(rcvid, EOK, NULL, 0);
                } else {
                    MsgReply(rcvid, EAGAIN, NULL, 0);
                }
                break;

            case NG_CMD_SUP_RM_STALL:
                if (rm_pid > 0) {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "cmd RM_STALL: sending SIGSTOP to %ssafety_rm pid=%d",
                               rm_owned ? "" : "adopted ", (int)rm_pid);
                    }
                    if (kill(rm_pid, SIGSTOP) != 0) {
                        int err = errno;
                        if (g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "kill(%d, SIGSTOP) failed: %s",
                                   (int)rm_pid, strerror(err));
                        }
                        if (MsgReply(rcvid, err, NULL, 0) == -1 && g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "MsgReply(RM_STALL) failed: %s",
                                   strerror(errno));
                        }
                    } else {
                        rm_stopped = 1;
                        if (MsgReply(rcvid, EOK, NULL, 0) == -1 && g_slog != NULL) {
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "MsgReply(RM_STALL) failed: %s",
                                   strerror(errno));
                        }
                    }
                } else {
                    if (g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "cmd RM_STALL: no safety_rm pid -> EAGAIN");
                    }
                    if (MsgReply(rcvid, EAGAIN, NULL, 0) == -1 && g_slog != NULL) {
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "MsgReply(RM_STALL, EAGAIN) failed: %s",
                               strerror(errno));
                    }
                }
                break;

            default:
                MsgReply(rcvid, ENOSYS, NULL, 0);
                break;
            }
            continue;
        }

        MsgReply(rcvid, ENOSYS, NULL, 0);
    }

    if (reset_pending) {
        MsgReply(reset_rcvid, EAGAIN, NULL, 0);
        reset_pending = 0;
        reset_rcvid = -1;
    }
    timer_delete(timer_id);
    if (worker_pid > 0)
        kill(worker_pid, SIGTERM);
    if (rm_owned && rm_pid > 0)
        kill(rm_pid, SIGTERM);
    if (hog_pid > 0)
        kill(hog_pid, SIGTERM);

    pthread_join(reaper_tid, NULL);
    pthread_mutex_destroy(&reaper.lock);

    ConnectDetach(reaper_coid);
    ConnectDetach(self_coid);
    if (guardian_coid >= 0 && name_close(guardian_coid) != 0 && g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "name_close(guardian coid=%d) failed: %s",
               guardian_coid, strerror(errno));
    }
    if (rm_fd >= 0)
        close(rm_fd);
    name_detach(attach, 0);

    if (g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_INFO, "supervisor exiting cleanly");

    return 0;
}
