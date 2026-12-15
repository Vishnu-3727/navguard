#define _QNX_SOURCE
/*
 * ngctl: QNX 8.0 command-line client for /dev/navguard/control.
 */

#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#include "ng_devctl.h"
#include "ng_ipc.h"
#include "ng_protocol.h"
#include "ng_safety_types.h"

static const char *state_name(uint8_t s)
{
    switch (s) {
    case NG_ST_INIT:     return "INIT";
    case NG_ST_NORMAL:   return "NORMAL";
    case NG_ST_DEGRADED: return "DEGRADED";
    case NG_ST_FAILSAFE: return "FAILSAFE";
    case NG_ST_LOCKOUT:  return "LOCKOUT";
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

static void usage(const char *prog)
{
    fprintf(stderr,
        "usage: %s [-U uid] <command> [args...]\n"
        "commands:\n"
        "  status\n"
        "  decision\n"
        "  faults\n"
        "  timing\n"
        "  read\n"
        "  propose <vx> <vy> <vz> <yaw> <roll> <pitch>\n"
        "  telem <gps> <conf> <est>\n"
        "  hb\n"
        "  worker <alive> <restarts>\n"
        "  reset\n"
        "  timing-reset\n",
        prog);
}

static int parse_f32(const char *s, float *out)
{
    char *end = NULL;
    float v = strtof(s, &end);
    if (end == s || *end != '\0')
        return -1;
    *out = v;
    return 0;
}

static int parse_u8(const char *s, uint8_t *out)
{
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (end == s || *end != '\0' || v < 0 || v > 255)
        return -1;
    *out = (uint8_t)v;
    return 0;
}

int main(int argc, char **argv)
{
    int argi = 1;
    int drop_uid = 0;
    uid_t target_uid = 0;

    if (argc >= 2 && strcmp(argv[1], "-U") == 0) {
        if (argc < 4) {
            usage(argv[0]);
            return 1;
        }
        char *end = NULL;
        long v = strtol(argv[2], &end, 10);
        if (end == argv[2] || *end != '\0' || v < 0) {
            fprintf(stderr, "invalid uid: %s\n", argv[2]);
            return 1;
        }
        drop_uid = 1;
        target_uid = (uid_t)v;
        argi = 3;
    }

    if (argi >= argc) {
        usage(argv[0]);
        return 1;
    }

    const char *cmd = argv[argi];
    int cmd_argc = argc - argi;
    char **cmd_argv = &argv[argi];

    int flags = (strcmp(cmd, "propose") == 0) ? O_RDWR : O_RDONLY;
    if (strcmp(cmd, "telem") == 0 || strcmp(cmd, "hb") == 0 ||
        strcmp(cmd, "worker") == 0 || strcmp(cmd, "reset") == 0 ||
        strcmp(cmd, "timing-reset") == 0) {
        flags = O_RDWR;
    }

    int fd = open(NG_RM_PATH, flags);
    if (fd < 0) {
        fprintf(stderr, "open(%s): %s\n", NG_RM_PATH, strerror(errno));
        return 1;
    }

    if (drop_uid && setuid(target_uid) != 0) {
        fprintf(stderr, "setuid(%u): %s\n", (unsigned)target_uid, strerror(errno));
        close(fd);
        return 1;
    }

    int rc = 0;

    if (strcmp(cmd, "status") == 0) {
        ng_rm_status_t st;
        int err = devctl(fd, NG_DCMD_GET_STATUS, &st, sizeof st, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(GET_STATUS): %s\n", strerror(err));
            rc = 1;
        } else {
            printf("state=%s fallback=%s worker_alive=%u restarts=%u\n",
                   state_name(st.state), action_name(st.fallback),
                   (unsigned)st.worker_alive, (unsigned)st.restarts);
            printf("gps_quality=%u nav_confidence=%u estimator_health=%u\n",
                   (unsigned)st.gps_quality, (unsigned)st.nav_confidence,
                   (unsigned)st.estimator_health);
            printf("telem_age_ns=%llu hb_age_ns=%llu proposal_age_ns=%llu\n",
                   (unsigned long long)st.telem_age_ns,
                   (unsigned long long)st.hb_age_ns,
                   (unsigned long long)st.proposal_age_ns);
            printf("loop_seq=%u proposals_accepted=%u proposals_rejected=%u "
                   "telem_accepted=%u transitions=%u\n",
                   (unsigned)st.loop_seq, (unsigned)st.proposals_accepted,
                   (unsigned)st.proposals_rejected, (unsigned)st.telem_accepted,
                   (unsigned)st.transitions);
        }
    } else if (strcmp(cmd, "decision") == 0) {
        ng_decision_t d;
        int err = devctl(fd, NG_DCMD_GET_DECISION, &d, sizeof d, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(GET_DECISION): %s\n", strerror(err));
            rc = 1;
        } else {
            printf("state=%s action=%s reason=%s vx=%.4f vy=%.4f vz=%.4f yaw=%.4f loop_seq=%u\n",
                   state_name(d.state), action_name(d.action),
                   reason_name(d.reason), (double)d.vx, (double)d.vy,
                   (double)d.vz, (double)d.yaw_rate, (unsigned)d.loop_seq);
        }
    } else if (strcmp(cmd, "faults") == 0) {
        ng_rm_faults_t f;
        int err = devctl(fd, NG_DCMD_GET_FAULTS, &f, sizeof f, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(GET_FAULTS): %s\n", strerror(err));
            rc = 1;
        } else {
            uint32_t n = (f.count < NG_RM_FAULT_RING_LEN)
                             ? f.count
                             : NG_RM_FAULT_RING_LEN;
            printf("count=%u\n", (unsigned)f.count);
            for (uint32_t i = 0u; i < n; i++) {
                const ng_rm_fault_entry_t *fe = &f.last[i];
                printf("  %s -> %s reason=%s t_ns=%llu telem_age_us=%lld hb_age_us=%lld prop_age_us=%lld\n",
                       state_name((uint8_t)fe->tr.from),
                       state_name((uint8_t)fe->tr.to),
                       reason_name((uint16_t)fe->tr.reason),
                       (unsigned long long)fe->tr.t_ns,
                       (long long)fe->telem_age_us,
                       (long long)fe->hb_age_us,
                       (long long)fe->prop_age_us);
            }
        }
    } else if (strcmp(cmd, "timing") == 0) {
        ng_rm_timing_t tm;
        int err = devctl(fd, NG_DCMD_GET_TIMING, &tm, sizeof tm, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(GET_TIMING): %s\n", strerror(err));
            rc = 1;
        } else {
            printf("ticks=%llu misses=%llu last_exec_ns=%llu max_exec_ns=%llu "
                   "last_period_ns=%llu min_period_ns=%llu max_period_ns=%llu "
                   "max_lateness_ns=%llu p50_exec_ns=%u p99_exec_ns=%u\n",
                   (unsigned long long)tm.ticks,
                   (unsigned long long)tm.misses,
                   (unsigned long long)tm.last_exec_ns,
                   (unsigned long long)tm.max_exec_ns,
                   (unsigned long long)tm.last_period_ns,
                   (unsigned long long)tm.min_period_ns,
                   (unsigned long long)tm.max_period_ns,
                   (unsigned long long)tm.max_lateness_ns,
                   (unsigned)tm.p50_exec_ns,
                   (unsigned)tm.p99_exec_ns);
        }
    } else if (strcmp(cmd, "read") == 0) {
        char buf[640];
        ssize_t n;
        while ((n = read(fd, buf, sizeof buf)) > 0) {
            fwrite(buf, 1u, (size_t)n, stdout);
        }
        if (n < 0) {
            fprintf(stderr, "read: %s\n", strerror(errno));
            rc = 1;
        }
    } else if (strcmp(cmd, "propose") == 0) {
        if (cmd_argc != 7) {
            usage(argv[0]);
            rc = 1;
        } else {
            ng_proposal_t p;
            if (parse_f32(cmd_argv[1], &p.vx) != 0 ||
                parse_f32(cmd_argv[2], &p.vy) != 0 ||
                parse_f32(cmd_argv[3], &p.vz) != 0 ||
                parse_f32(cmd_argv[4], &p.yaw_rate) != 0 ||
                parse_f32(cmd_argv[5], &p.roll) != 0 ||
                parse_f32(cmd_argv[6], &p.pitch) != 0) {
                fprintf(stderr, "invalid float argument\n");
                rc = 1;
            } else {
                ssize_t w = write(fd, &p, sizeof p);
                if (w != (ssize_t)sizeof p) {
                    fprintf(stderr, "write: %s\n", strerror(errno));
                    rc = 1;
                }
            }
        }
    } else if (strcmp(cmd, "telem") == 0) {
        if (cmd_argc != 4) {
            usage(argv[0]);
            rc = 1;
        } else {
            ng_rm_telem_t t;
            memset(&t, 0, sizeof t);
            if (parse_u8(cmd_argv[1], &t.telem.gps_quality) != 0 ||
                parse_u8(cmd_argv[2], &t.telem.nav_confidence) != 0 ||
                parse_u8(cmd_argv[3], &t.telem.estimator_health) != 0) {
                fprintf(stderr, "invalid telemetry argument\n");
                rc = 1;
            } else {
                int err = devctl(fd, NG_DCMD_SET_TELEMETRY, &t, sizeof t, NULL);
                if (err != EOK) {
                    fprintf(stderr, "devctl(SET_TELEMETRY): %s\n", strerror(err));
                    rc = 1;
                }
            }
        }
    } else if (strcmp(cmd, "hb") == 0) {
        int err = devctl(fd, NG_DCMD_HEARTBEAT, NULL, 0, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(HEARTBEAT): %s\n", strerror(err));
            rc = 1;
        }
    } else if (strcmp(cmd, "worker") == 0) {
        if (cmd_argc != 3) {
            usage(argv[0]);
            rc = 1;
        } else {
            ng_rm_worker_t w;
            if (parse_u8(cmd_argv[1], &w.alive) != 0 ||
                parse_u8(cmd_argv[2], &w.restarts_in_window) != 0) {
                fprintf(stderr, "invalid worker argument\n");
                rc = 1;
            } else {
                int err = devctl(fd, NG_DCMD_SET_WORKER, &w, sizeof w, NULL);
                if (err != EOK) {
                    fprintf(stderr, "devctl(SET_WORKER): %s\n", strerror(err));
                    rc = 1;
                }
            }
        }
    } else if (strcmp(cmd, "reset") == 0) {
        int handled = 0;
        int sup_coid = name_open(NG_SUP_NAME, 0);
        if (sup_coid >= 0) {
            ng_ipc_cmd_t sup_cmd;
            memset(&sup_cmd, 0, sizeof sup_cmd);
            sup_cmd.type = NG_IPC_TYPE;
            sup_cmd.cmd = NG_CMD_SUP_OPERATOR_RESET;

            struct sigevent ev;
            SIGEV_UNBLOCK_INIT(&ev);
            uint64_t timeout_ns = 1500000000ull; /* 1500 ms */
            TimerTimeout(CLOCK_MONOTONIC,
                         _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                         &ev, &timeout_ns, NULL);
            long s_rc = MsgSend(sup_coid, &sup_cmd, sizeof sup_cmd, NULL, 0);
            int send_err = errno;
            name_close(sup_coid);
            if (s_rc == EOK) {
                printf("OK\n");
                handled = 1;
            } else if (s_rc == EAGAIN) {
                printf("REFUSED\n");
                handled = 1;
            } else if (s_rc != -1) {
                fprintf(stderr, "supervisor(OPERATOR_RESET): %s\n",
                        strerror((int)s_rc));
                rc = 1;
                handled = 1;
            } else if (send_err == ETIMEDOUT) {
                fprintf(stderr, "supervisor(OPERATOR_RESET): %s\n",
                        strerror(send_err));
                rc = 1;
                handled = 1;
            }
        }
        if (!handled) {
            int err = devctl(fd, NG_DCMD_OPERATOR_RESET, NULL, 0, NULL);
            if (err == EOK) {
                printf("OK\n");
            } else if (err == EAGAIN) {
                printf("REFUSED\n");
            } else {
                fprintf(stderr, "devctl(OPERATOR_RESET): %s\n", strerror(err));
                rc = 1;
            }
        }
    } else if (strcmp(cmd, "timing-reset") == 0) {
        int err = devctl(fd, NG_DCMD_RESET_TIMING, NULL, 0, NULL);
        if (err != EOK) {
            fprintf(stderr, "devctl(RESET_TIMING): %s\n", strerror(err));
            rc = 1;
        } else {
            printf("OK\n");
        }
    } else {
        usage(argv[0]);
        rc = 1;
    }

    close(fd);
    return rc;
}
