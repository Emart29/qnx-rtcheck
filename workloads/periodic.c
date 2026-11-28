/*
 * periodic: a fixed-period real-time task for timing checks.
 *
 * Runs a SCHED_FIFO thread that wakes every PERIOD_US microseconds using
 * absolute-time clock_nanosleep, measures how late each wake-up was, and
 * prints one line per sample: "<seq> <lateness_ns>". A summary line
 * "summary samples=<n> max_ns=<m> mean_ns=<a>" ends the output.
 *
 * usage: periodic [period_us=1000] [samples=2000] [priority=50]
 */
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static int64_t ts_ns(const struct timespec *t) { return (int64_t)t->tv_sec * 1000000000LL + t->tv_nsec; }

int main(int argc, char **argv) {
    long period_us = argc > 1 ? atol(argv[1]) : 1000;
    long samples = argc > 2 ? atol(argv[2]) : 2000;
    int prio = argc > 3 ? atoi(argv[3]) : 50;

    struct sched_param sp = { .sched_priority = prio };
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc != 0) fprintf(stderr, "warning: SCHED_FIFO %d not set: %s\n", prio, strerror(rc));

    int64_t *late = calloc((size_t)samples, sizeof *late);
    if (!late) return 1;

    struct timespec next, now;
    clock_gettime(CLOCK_MONOTONIC, &next);
    for (long i = 0; i < samples; i++) {
        next.tv_nsec += period_us * 1000;
        while (next.tv_nsec >= 1000000000L) { next.tv_nsec -= 1000000000L; next.tv_sec++; }
        while ((rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL)) == EINTR) {}
        clock_gettime(CLOCK_MONOTONIC, &now);
        late[i] = ts_ns(&now) - ts_ns(&next);
    }

    int64_t max = 0, sum = 0;
    for (long i = 0; i < samples; i++) {
        printf("%ld %lld\n", i, (long long)late[i]);
        if (late[i] > max) max = late[i];
        sum += late[i];
    }
    printf("summary samples=%ld period_us=%ld max_ns=%lld mean_ns=%lld\n",
           samples, period_us, (long long)max, (long long)(sum / (samples ? samples : 1)));
    free(late);
    return 0;
}
