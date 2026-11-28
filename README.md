# qnx-rtcheck

Timing checks for QNX 8.0 programs, in CI. Run your program on a QNX target, record a kernel trace with `tracelogger`, and let `rtcheck` fail the build when a thread misses its timing budget: wake-up latency, time blocked on a lock, or priority inversion (lower-priority work running while a high-priority thread waits).

## What it caught

The demo in `workloads/inversion.c` is the classic priority inversion: a low-priority thread holds a lock, a medium-priority thread hogs the CPU, and a high-priority thread that needs the lock every 5 ms (3 ms deadline) waits. Built with a plain semaphore, then with a priority-inheritance mutex, run on QNX 8.0 in QEMU on a GitHub runner:

| Build | rtcheck: longest lock wait | rtcheck: lower-priority work while waiting | Program's own count of missed deadlines |
|---|---|---|---|
| semaphore | **12,031 µs (40 violations) — FAIL** | **12,031 µs, mostly `rt_med` — FAIL** | 40 of 200 |
| mutex with `PTHREAD_PRIO_INHERIT` | 23 µs — pass | 0.9 µs — pass | 0 of 200 |

rtcheck reads only the kernel trace, yet finds the same 40 misses the program measured itself, and names the thread responsible.

## How it works

1. `ci/install-qnx.sh` installs QNX SDP 8.0 on a Linux runner from myQNX credentials stored as GitHub secrets. The free licence is activated for the job and released on exit; logs mask the account email and licence key.
2. `ci/smoke-qemu.sh` builds the workloads with `qcc`, boots a QNX 8.0 x86_64 image (`mkqnximage`, QEMU with KVM), and runs each workload under `tracelogger -w` (wide mode records thread priorities). `traceprinter` decodes the trace on the target.
3. `rtcheck` (Python, no dependencies) parses the trace, rebuilds each thread's state timeline and which thread held each CPU, and checks the rules in `rules/*.toml`. It writes a Markdown table to the GitHub job summary and JUnit XML for test reporting, and exits non-zero on a violation.

## Rules

```toml
[[thread]]
match = "inversion/rt_high$"   # regex on "process/thread"
max_ready_us = 200             # READY -> RUNNING
max_blocked_us = 3000          # one wait on a mutex, semaphore or condvar
max_inversion_us = 500         # lower-priority work on its CPU while it waited
```

## Run it on your own trace

```bash
python3 -m rtcheck my.trace --summary                      # latency table, every thread
python3 -m rtcheck my.trace --rules rules.toml --junit rtcheck.xml
```

`my.trace` is `traceprinter` output from `tracelogger -w`.

Built for the QNX Global Hackathon 2026.
