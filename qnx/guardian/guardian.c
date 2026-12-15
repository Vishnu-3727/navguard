#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 Guardian Process (guardian).
 *
 * Root-level watchdog above the supervisor: attaches NG_GUARDIAN_NAME,
 * posix_spawn()s the supervisor (-s path, default /tmp/supervisor), reaps it
 * in a waitpid() thread that wakes this process with a pulse, and respawns it
 * 200 ms after any exit (5 respawns per 60 s, re-armed when the window drains).
 *
 * A 50 ms tick checks NG_PULSE_GUARDIAN_HB: after a 1500 ms startup grace,
 * 500 ms without a heartbeat means the supervisor is hung, so it is SIGKILLed
 * and the reaper respawns it. Pulses are accepted only from the supervisor
 * pid, verified via the pulse scoid and ConnectClientInfo (MsgReceive does not
 * fill _msg_info for pulses).
 *
 * No network inputs and no control commands: the only successful message is
 * _IO_CONNECT for name_open.
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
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
#include "ng_ipc.h"
#include "restart_policy.h"

extern char **environ;

typedef union {
    struct _pulse pulse;
    uint16_t      type;
} gd_msg_t;

typedef struct {
    uint64_t timestamps[NG_GUARDIAN_MAX_RESPAWNS];
    uint32_t total_respawns;
} gd_restart_t;

typedef struct {
    pid_t        supervisor_pid;
    uint64_t     spawn_ns;
    uint64_t     last_hb_ns;
    int          hb_stale_killed;
    gd_restart_t restarts;
    int          pending_respawn;
    int          respawn_capped;
    uint64_t     respawn_at_ns;
} gd_state_t;

static atomic_int     g_stop = 0;
static slog2_buffer_t g_slog = NULL;

static pthread_mutex_t g_exit_lock = PTHREAD_MUTEX_INITIALIZER;
static pid_t g_exit_pid = -1;
static int   g_exit_status = 0;
static int   g_exit_valid = 0;
static int   g_reaper_coid = -1;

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
    cfg.buffer_set_name = "navguard_guardian";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "guardian";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) != 0)
        g_slog = NULL;
}

static pid_t pulse_sender_pid(const struct _pulse *pulse)
{
    static atomic_int warned = 0;
    struct _client_info ci;
    int scoid = pulse->scoid;

    if (scoid <= 0)
        return (pid_t)-1;
    memset(&ci, 0, sizeof ci);
    if (ConnectClientInfo(scoid, &ci, 0) != 0) {
        if (g_slog != NULL && atomic_exchange(&warned, 1) == 0)
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "heartbeat ConnectClientInfo failed: %s", strerror(errno));
        return (pid_t)-1;
    }
    return (pid_t)ci.pid;
}

static void drop_privileges(void)
{
    /* Same pattern as supervisor.c: keep only what spawning the supervisor,
     * name_attach, and its child setup need; deny and lock the rest. */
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

    if (rc != 0 && g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_WARNING,
               "procmgr_ability failed: %s (continuing)", strerror(errno));
}

static int spawn_supervisor(const char *path, pid_t *out_pid)
{
    char *argv_sup[] = { (char *)path, NULL };
    pid_t pid = -1;
    int rc = posix_spawn(&pid, path, NULL, NULL, argv_sup, environ);
    if (rc != 0) {
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "posix_spawn(%s) failed: %s", path, strerror(rc));
        return -1;
    }
    *out_pid = pid;
    if (g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_INFO,
               "spawned supervisor %s pid=%d", path, (int)pid);
    printf("guardian: spawned %s pid=%d\n", path, (int)pid);
    fflush(stdout);
    return 0;
}

static uint32_t restart_count(gd_restart_t *r, uint64_t now_ns)
{
    uint32_t count = 0u;
    for (size_t i = 0u; i < NG_GUARDIAN_MAX_RESPAWNS; i++) {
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

static int restart_record(gd_restart_t *r, uint64_t now_ns,
                          uint32_t *out_in_window)
{
    uint32_t count = restart_count(r, now_ns);
    if (count >= NG_GUARDIAN_MAX_RESPAWNS) {
        *out_in_window = count;
        return 0;
    }
    for (size_t i = 0u; i < NG_GUARDIAN_MAX_RESPAWNS; i++) {
        if (r->timestamps[i] == 0u) {
            r->timestamps[i] = now_ns;
            break;
        }
    }
    r->total_respawns++;
    *out_in_window = count + 1u;
    return 1;
}

static void handle_supervisor_exit(gd_state_t *s, pid_t pid, int status)
{
    s->supervisor_pid = -1;
    s->spawn_ns = 0u;
    s->last_hb_ns = 0u;
    s->hb_stale_killed = 0;

    if (g_slog != NULL) {
        if (WIFSIGNALED(status))
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "supervisor pid=%d killed by signal %d",
                   (int)pid, WTERMSIG(status));
        else if (WIFEXITED(status))
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "supervisor pid=%d exited with code %d",
                   (int)pid, WEXITSTATUS(status));
        else
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "supervisor pid=%d exited status=0x%x",
                   (int)pid, (unsigned)status);
    }
    if (atomic_load(&g_stop))
        return;

    uint64_t now_ns = monotonic_ns();
    uint32_t in_window = 0u;
    if (restart_record(&s->restarts, now_ns, &in_window)) {
        s->pending_respawn = 1;
        s->respawn_at_ns = now_ns + NG_GUARDIAN_RESPAWN_DELAY_NS;
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_INFO,
                   "scheduling supervisor respawn in %u ms (respawns_60s=%u total=%u)",
                   (unsigned)NG_GUARDIAN_RESPAWN_DELAY_MS,
                   (unsigned)in_window,
                   (unsigned)s->restarts.total_respawns);
    } else {
        s->pending_respawn = 0;
        s->respawn_capped = 1;
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "supervisor respawn cap (%u per 60 s) reached (total=%u); "
                   "not respawning until the window drains",
                   (unsigned)NG_GUARDIAN_MAX_RESPAWNS,
                   (unsigned)s->restarts.total_respawns);
    }
}

static void *reaper_thread(void *arg)
{
    (void)arg;
    for (;;) {
        int status = 0;
        pid_t pid = waitpid(-1, &status, 0);
        if (pid > 0) {
            pthread_mutex_lock(&g_exit_lock);
            g_exit_pid = pid;
            g_exit_status = status;
            g_exit_valid = 1;
            pthread_mutex_unlock(&g_exit_lock);
            /* Wake the main loop; the tick also drains the exit slot. */
            if (MsgSendPulse(g_reaper_coid, -1, NG_PULSE_TICK, (int)pid) != 0 &&
                g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "reaper MsgSendPulse(exit, pid=%d) failed: %s",
                       (int)pid, strerror(errno));
            continue;
        }
        if (errno == EINTR && !atomic_load(&g_stop))
            continue;
        if (errno == ECHILD && !atomic_load(&g_stop)) {
            struct timespec ts = { 0, 20000000L }; /* 20 ms */
            nanosleep(&ts, NULL);
            continue;
        }
        break;
    }
    return NULL;
}

static int take_exit_status(pid_t pid, int *out_status)
{
    int found = 0;
    pthread_mutex_lock(&g_exit_lock);
    if (g_exit_valid && g_exit_pid == pid) {
        *out_status = g_exit_status;
        g_exit_valid = 0;
        found = 1;
    }
    pthread_mutex_unlock(&g_exit_lock);
    return found;
}

static void set_fifo(void)
{
    struct sched_param sp;
    memset(&sp, 0, sizeof sp);
    sp.sched_priority = NG_GUARDIAN_PRIO;
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc != 0 && g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_WARNING,
               "pthread_setschedparam(SCHED_FIFO, %d) failed: %s (continuing)",
               NG_GUARDIAN_PRIO, strerror(rc));
}

int main(int argc, char **argv)
{
    const char *sup_path = NG_GUARDIAN_DEFAULT_SUP_PATH;
    gd_state_t state;
    name_attach_t *attach = NULL;
    timer_t timer_id;
    pthread_t reaper_tid;
    int self_coid = -1;
    int reaper_coid = -1;
    int have_timer = 0;
    int have_reaper = 0;
    int rc = 1;
    int opt;

    memset(&state, 0, sizeof state);
    state.supervisor_pid = -1;
    memset(&timer_id, 0, sizeof timer_id);

    while ((opt = getopt(argc, argv, "s:")) != -1) {
        if (opt == 's') {
            sup_path = optarg;
        } else {
            fprintf(stderr, "usage: %s [-s path_to_supervisor]\n", argv[0]);
            return 1;
        }
    }

    init_slog2();
    if (g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_INFO,
               "starting name=%s supervisor=%s prio=%d",
               NG_GUARDIAN_NAME, sup_path, NG_GUARDIAN_PRIO);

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

    attach = name_attach(NULL, NG_GUARDIAN_NAME, 0);
    if (attach == NULL) {
        perror("name_attach");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "name_attach(%s) failed: %s",
                   NG_GUARDIAN_NAME, strerror(errno));
        return 1;
    }

    self_coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid,
                              _NTO_SIDE_CHANNEL, 0);
    reaper_coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid,
                                _NTO_SIDE_CHANNEL, 0);
    if (self_coid == -1 || reaper_coid == -1) {
        perror("ConnectAttach");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "ConnectAttach failed: %s", strerror(errno));
        goto done;
    }
    g_reaper_coid = reaper_coid;

    struct sigevent ev;
    SIGEV_PULSE_INIT(&ev, self_coid, -1, NG_PULSE_TICK, 0);
    if (timer_create(CLOCK_MONOTONIC, &ev, &timer_id) != 0) {
        perror("timer_create");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "timer_create failed: %s", strerror(errno));
        goto done;
    }
    have_timer = 1;

    struct itimerspec its;
    its.it_value.tv_sec = 0;
    its.it_value.tv_nsec = (long)NG_MS_TO_NS(NG_GUARDIAN_TICK_MS);
    its.it_interval = its.it_value;
    if (timer_settime(timer_id, 0, &its, NULL) != 0) {
        perror("timer_settime");
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_ERROR,
                   "timer_settime failed: %s", strerror(errno));
        goto done;
    }

    set_fifo();

    pthread_attr_t attr;
    struct sched_param rsp;
    int a_rc = pthread_attr_init(&attr);
    if (a_rc == 0) {
        memset(&rsp, 0, sizeof rsp);
        rsp.sched_priority = NG_GUARDIAN_PRIO;
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
        pthread_attr_setschedparam(&attr, &rsp);
    } else if (g_slog != NULL) {
        slog2f(g_slog, 0, SLOG2_WARNING,
               "pthread_attr_init failed: %s (default scheduling)", strerror(a_rc));
    }
    int t_rc = pthread_create(&reaper_tid, (a_rc == 0) ? &attr : NULL,
                              reaper_thread, NULL);
    if (a_rc == 0)
        pthread_attr_destroy(&attr);
    if (t_rc != 0) {
        if (g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "pthread_create(reaper, SCHED_FIFO, %d) failed: %s "
                   "(retrying default scheduling)",
                   NG_GUARDIAN_PRIO, strerror(t_rc));
        if (pthread_create(&reaper_tid, NULL, reaper_thread, NULL) != 0) {
            perror("pthread_create");
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_ERROR,
                       "pthread_create(reaper) failed");
            goto done;
        }
    }
    have_reaper = 1;

    drop_privileges();

    if (spawn_supervisor(sup_path, &state.supervisor_pid) != 0) {
        state.supervisor_pid = -1;
        state.pending_respawn = 1;
        state.respawn_at_ns = monotonic_ns() + NG_GUARDIAN_RESPAWN_DELAY_NS;
    } else {
        state.spawn_ns = monotonic_ns();
    }

    printf("guardian: name=%s supervisor=%s prio=%d\n",
           NG_GUARDIAN_NAME, sup_path, NG_GUARDIAN_PRIO);
    fflush(stdout);

    while (!atomic_load(&g_stop)) {
        gd_msg_t msg;
        int rcvid = MsgReceive(attach->chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            if (errno == EINTR)
                continue;
            if (g_slog != NULL)
                slog2f(g_slog, 0, SLOG2_WARNING,
                       "MsgReceive failed: %s", strerror(errno));
            break;
        }

        if (rcvid == 0) {
            if (msg.pulse.code == NG_PULSE_GUARDIAN_HB) {
                pid_t hb_pid = pulse_sender_pid(&msg.pulse);
                if (state.supervisor_pid > 0 &&
                    hb_pid == state.supervisor_pid) {
                    state.last_hb_ns = monotonic_ns();
                } else if (g_slog != NULL) {
                    static atomic_int warned = 0;
                    if (atomic_exchange(&warned, 1) == 0)
                        slog2f(g_slog, 0, SLOG2_WARNING,
                               "heartbeat from pid=%d ignored (supervisor pid=%d)",
                               (int)hb_pid, (int)state.supervisor_pid);
                }
            } else if (msg.pulse.code == NG_PULSE_TICK) {
                uint64_t now_ns = monotonic_ns();
                int status = 0;

                if (state.supervisor_pid > 0 &&
                    take_exit_status(state.supervisor_pid, &status))
                    handle_supervisor_exit(&state, state.supervisor_pid, status);

                if (state.supervisor_pid > 0 && !state.hb_stale_killed) {
                    int expired = 0;
                    if (state.last_hb_ns != 0u) {
                        expired = now_ns >= state.last_hb_ns &&
                            (now_ns - state.last_hb_ns) > NG_GUARDIAN_HB_STALE_NS;
                    } else if (state.spawn_ns != 0u) {
                        expired = now_ns >= state.spawn_ns &&
                            (now_ns - state.spawn_ns) >
                                NG_GUARDIAN_STARTUP_GRACE_NS;
                    }
                    if (expired) {
                        if (g_slog != NULL)
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "stalled supervisor pid=%d (%s expired), "
                                   "sending SIGKILL",
                                   (int)state.supervisor_pid,
                                   (state.last_hb_ns != 0u) ? "hb" : "startup grace");
                        if (kill(state.supervisor_pid, SIGKILL) != 0 &&
                            g_slog != NULL)
                            slog2f(g_slog, 0, SLOG2_WARNING,
                                   "kill(%d, SIGKILL) failed: %s",
                                   (int)state.supervisor_pid, strerror(errno));
                        state.hb_stale_killed = 1;
                    }
                }

                /* The cap re-arms once every exit leaves the 60 s window. */
                if (state.respawn_capped && state.supervisor_pid <= 0 &&
                    restart_count(&state.restarts, now_ns) == 0u) {
                    state.respawn_capped = 0;
                    state.pending_respawn = 1;
                    state.respawn_at_ns = now_ns + NG_GUARDIAN_RESPAWN_DELAY_NS;
                    if (g_slog != NULL)
                        slog2f(g_slog, 0, SLOG2_INFO,
                               "supervisor respawn window drained; re-arming");
                }

                if (state.pending_respawn && state.supervisor_pid <= 0 &&
                    !state.respawn_capped && now_ns >= state.respawn_at_ns) {
                    state.pending_respawn = 0;
                    if (spawn_supervisor(sup_path, &state.supervisor_pid) == 0) {
                        state.spawn_ns = monotonic_ns();
                        state.hb_stale_killed = 0;
                    } else {
                        state.supervisor_pid = -1;
                        state.pending_respawn = 1;
                        state.respawn_at_ns =
                            now_ns + NG_GUARDIAN_RESPAWN_DELAY_NS;
                    }
                }
            } else if (msg.pulse.code == _PULSE_CODE_DISCONNECT) {
                if (ConnectDetach(msg.pulse.scoid) != 0 && g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "ConnectDetach(disconnect) failed: %s", strerror(errno));
            } else if (msg.pulse.code == _PULSE_CODE_UNBLOCK) {
                int unblock_rcvid = (int)msg.pulse.value.sival_int;
                if (MsgError(unblock_rcvid, EINTR) != 0 && g_slog != NULL)
                    slog2f(g_slog, 0, SLOG2_WARNING,
                           "MsgError(unblock rcvid=%d) failed: %s",
                           unblock_rcvid, strerror(errno));
            }
            continue;
        }

        int reply = (msg.type == _IO_CONNECT) ? EOK : ENOSYS;
        if (MsgReply(rcvid, reply, NULL, 0) != 0 && g_slog != NULL)
            slog2f(g_slog, 0, SLOG2_WARNING,
                   "MsgReply(%d) failed: %s", reply, strerror(errno));
    }

    rc = 0;

done:
    if (state.supervisor_pid > 0 && kill(state.supervisor_pid, SIGTERM) != 0 &&
        g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_WARNING, "kill(%d, SIGTERM) failed: %s",
               (int)state.supervisor_pid, strerror(errno));
    if (have_timer)
        timer_delete(timer_id);
    if (have_reaper)
        pthread_join(reaper_tid, NULL);
    if (reaper_coid != -1)
        ConnectDetach(reaper_coid);
    if (self_coid != -1)
        ConnectDetach(self_coid);
    if (attach != NULL)
        name_detach(attach, 0);

    if (g_slog != NULL)
        slog2f(g_slog, 0, SLOG2_INFO, "guardian exiting (rc=%d)", rc);

    return rc;
}
