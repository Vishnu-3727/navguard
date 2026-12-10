#define _QNX_SOURCE
/*
 * NavGuard QNX 8.0 CPU-stress load generator (cpu_hog).
 *
 * Spawns worker threads that spin on volatile arithmetic until SIGTERM/SIGINT.
 * Default: 4 threads at priority 10, SCHED_RR (below telemetry_rx at 30 and
 * the safety loop at 50).
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define HOG_DEFAULT_THREADS 4
#define HOG_MAX_THREADS     64
#define HOG_DEFAULT_PRIO    10

static atomic_int g_stop = 0;

static void on_signal(int sig)
{
    (void)sig;
    atomic_store(&g_stop, 1);
}

static void *hog_worker(void *arg)
{
    (void)arg;
    volatile uint64_t acc = 1u;
    uint64_t step = 0x9e3779b97f4a7c15ull;

    while (!atomic_load_explicit(&g_stop, memory_order_relaxed)) {
        for (int i = 0; i < 1024; i++) {
            acc = acc * 6364136223846793005ull + step;
            acc ^= (acc >> 17);
        }
    }
    return NULL;
}

static void usage(const char *prog)
{
    fprintf(stderr,
            "usage: %s [-t threads] [-p prio] [-s policy fifo|rr|other]\n",
            prog);
}

int main(int argc, char **argv)
{
    int threads = HOG_DEFAULT_THREADS;
    int prio = HOG_DEFAULT_PRIO;
    int policy = SCHED_RR;
    const char *policy_name = "rr";

    int opt;
    while ((opt = getopt(argc, argv, "t:p:s:")) != -1) {
        switch (opt) {
        case 't': {
            long v = strtol(optarg, NULL, 10);
            if (v <= 0 || v > HOG_MAX_THREADS) {
                fprintf(stderr, "invalid threads (1..%d): %s\n",
                        HOG_MAX_THREADS, optarg);
                return 1;
            }
            threads = (int)v;
            break;
        }
        case 'p': {
            long v = strtol(optarg, NULL, 10);
            if (v < 0 || v > 255) {
                fprintf(stderr, "invalid prio: %s\n", optarg);
                return 1;
            }
            prio = (int)v;
            break;
        }
        case 's':
            if (strcmp(optarg, "fifo") == 0) {
                policy = SCHED_FIFO;
                policy_name = "fifo";
            } else if (strcmp(optarg, "rr") == 0) {
                policy = SCHED_RR;
                policy_name = "rr";
            } else if (strcmp(optarg, "other") == 0) {
                policy = SCHED_OTHER;
                policy_name = "other";
            } else {
                fprintf(stderr, "invalid policy (fifo|rr|other): %s\n", optarg);
                return 1;
            }
            break;
        default:
            usage(argv[0]);
            return 1;
        }
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    pthread_attr_t attr;
    pthread_attr_init(&attr);
    int use_explicit = 0;

    if (pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED) == 0 &&
        pthread_attr_setschedpolicy(&attr, policy) == 0) {
        struct sched_param sp;
        memset(&sp, 0, sizeof sp);
        sp.sched_priority = prio;
        if (pthread_attr_setschedparam(&attr, &sp) == 0)
            use_explicit = 1;
    }

    printf("cpu_hog: starting threads=%d prio=%d policy=%s\n",
           threads, prio, policy_name);
    fflush(stdout);

    pthread_t tids[HOG_MAX_THREADS];
    int created = 0;
    for (int i = 0; i < threads; i++) {
        int rc = pthread_create(&tids[i], use_explicit ? &attr : NULL,
                                hog_worker, NULL);
        if (rc != 0 && use_explicit) {
            /* Fall back to default scheduling if explicit priority is not permitted. */
            rc = pthread_create(&tids[i], NULL, hog_worker, NULL);
        }
        if (rc != 0) {
            fprintf(stderr, "cpu_hog: pthread_create failed: %s\n",
                    strerror(rc));
            atomic_store(&g_stop, 1);
            break;
        }
        created++;
    }

    pthread_attr_destroy(&attr);

    for (int i = 0; i < created; i++)
        pthread_join(tids[i], NULL);

    return 0;
}
