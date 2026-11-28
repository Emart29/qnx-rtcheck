#define _GNU_SOURCE
/*
 * inversion: the classic priority-inversion scenario, with and without a fix.
 *
 *   low  (prio 10): takes the shared lock every ~10 ms and holds it ~1 ms
 *   med  (prio 20): wakes every 25 ms and burns CPU for ~30 ms
 *   high (prio 30): needs the lock every 5 ms, with a 2 ms deadline
 *
 * mode "sem":   the lock is a POSIX semaphore (no priority inheritance), so
 *               med preempts low while high waits -> unbounded inversion.
 * mode "mutex": the lock is a pthread mutex with PTHREAD_PRIO_INHERIT, so low
 *               is boosted to high's priority and finishes quickly.
 *
 * All threads are pinned to CPU 0 so they compete for one core.
 * Prints "high <iteration> wait_ns=<n>" lines and a summary line.
 *
 * usage: inversion sem|mutex [iterations=20]
 */
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#ifdef __QNX__
#include <sys/neutrino.h>
#endif

static int use_sem;
static sem_t sem;
static pthread_mutex_t mtx;
static volatile int stop;
static int iterations = 20;

static int64_t now_ns(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec;
}
static void spin_ns(int64_t ns) { int64_t end = now_ns() + ns; while (now_ns() < end) {} }
static void lock(void) { if (use_sem) sem_wait(&sem); else pthread_mutex_lock(&mtx); }
static void unlock(void) { if (use_sem) sem_post(&sem); else pthread_mutex_unlock(&mtx); }

static void setup_thread(const char *name, int prio) {
    struct sched_param sp = { .sched_priority = prio };
    pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    pthread_setname_np(pthread_self(), name);
#ifdef __QNX__
    ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)1); /* CPU 0 only */
#endif
}

static void *low(void *a) {
    (void)a; setup_thread("rt_low", 10);
    while (!stop) { lock(); spin_ns(1000000); unlock(); usleep(9000); }
    return NULL;
}
static void *med(void *a) {
    (void)a; setup_thread("rt_med", 20);
    while (!stop) { usleep(25000); spin_ns(30000000); }
    return NULL;
}
static void *high(void *a) {
    (void)a; setup_thread("rt_high", 30);
    int64_t worst = 0, missed = 0;
    for (int i = 0; i < iterations; i++) {
        usleep(5000);
        int64_t t0 = now_ns();
        lock(); spin_ns(200000); unlock();
        int64_t w = now_ns() - t0;
        if (w > worst) worst = w;
        if (w > 2000000) missed++;
        printf("high %d wait_ns=%lld\n", i, (long long)w);
    }
    printf("summary mode=%s iterations=%d worst_ns=%lld deadline_misses=%lld\n",
           use_sem ? "sem" : "mutex", iterations, (long long)worst, (long long)missed);
    stop = 1;
    return NULL;
}

int main(int argc, char **argv) {
    if (argc < 2 || (strcmp(argv[1], "sem") && strcmp(argv[1], "mutex"))) {
        fprintf(stderr, "usage: %s sem|mutex [iterations]\n", argv[0]); return 2;
    }
    use_sem = !strcmp(argv[1], "sem");
    if (argc > 2) iterations = atoi(argv[2]);
    sem_init(&sem, 0, 1);
    pthread_mutexattr_t ma; pthread_mutexattr_init(&ma);
    pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
    pthread_mutex_init(&mtx, &ma);
    setup_thread("rt_main", 40);
    pthread_t tl, tm, th;
    pthread_create(&tl, NULL, low, NULL);
    usleep(2000);
    pthread_create(&tm, NULL, med, NULL);
    pthread_create(&th, NULL, high, NULL);
    pthread_join(th, NULL);
    pthread_join(tm, NULL);
    pthread_join(tl, NULL);
    return 0;
}
