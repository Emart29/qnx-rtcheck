# qnx-rtcheck

[![QNX SDP setup check](https://github.com/Emart29/qnx-rtcheck/actions/workflows/qnx-setup.yml/badge.svg)](https://github.com/Emart29/qnx-rtcheck/actions/workflows/qnx-setup.yml)
[![rtcheck unit tests](https://github.com/Emart29/qnx-rtcheck/actions/workflows/unit.yml/badge.svg)](https://github.com/Emart29/qnx-rtcheck/actions/workflows/unit.yml)
[![Action self-test](https://github.com/Emart29/qnx-rtcheck/actions/workflows/action-selftest.yml/badge.svg)](https://github.com/Emart29/qnx-rtcheck/actions/workflows/action-selftest.yml)

Timing checks for QNX 8.0 programs, in CI. Run your program on a QNX target, record a kernel trace with `tracelogger`, and let `rtcheck` fail the build when a thread misses its timing budget: wake-up latency, time blocked on a lock, or priority inversion (lower-priority work running while a high-priority thread waits).

**Demo video (2:29):** https://youtu.be/uakn8jpFYvA · **Codelab:** [Real-time timing checks for QNX 8.0 in GitHub Actions](docs/TUTORIAL.md)

## Why it matters

QNX runs software where a late answer is a wrong answer: brake and driver-assistance controllers, medical devices, industrial robots and rail signalling. In those systems a change that passes every functional test can still break timing. One extra lock, a priority set one level too low or a new busy thread is enough, and nothing fails until the product is under load. The best-known case is Mars Pathfinder in 1997: a priority inversion made a high-priority task miss its deadline and the lander kept resetting until engineers reproduced it on a copy on Earth and uploaded a fix that turned on priority inheritance.

Timing problems are usually found late, by an engineer reading a trace in the QNX Momentics System Profiler. qnx-rtcheck moves that check into CI: every push runs the program on QNX, records the kernel trace, and fails the build with the thread, the wait and the thread responsible, before the change is merged. The rules file states the timing budget in reviewable text, and the JUnit and timeline outputs give a record of each run.

QNX is the right foundation for this because the guarantees being checked are QNX's own: `SCHED_FIFO` priorities, priority-inheritance mutexes and a kernel trace (`tracelogger`) that records every state change of every thread. rtcheck checks that the application uses them correctly.

## What it caught

The demo in `workloads/inversion.c` is the classic priority inversion: a low-priority thread holds a lock, a medium-priority thread hogs the CPU, and a high-priority thread that needs the lock every 5 ms (3 ms deadline) waits. Built with a plain semaphore, then with a priority-inheritance mutex, run on QNX 8.0 in QEMU on a GitHub runner:

| Build | rtcheck: longest lock wait | rtcheck: lower-priority work while waiting | Program's own count of missed deadlines |
|---|---|---|---|
| semaphore | **12,031 µs (40 violations) — FAIL** | **12,031 µs, mostly `rt_med` — FAIL** | 40 of 200 |
| mutex with `PTHREAD_PRIO_INHERIT` | 23 µs — pass | 0.9 µs — pass | 0 of 200 |

rtcheck reads only the kernel trace, yet finds the same 40 misses the program measured itself, and names the thread responsible.

### What it looks like

`--svg` draws the worst case as a timeline (CI uploads it with the results). Semaphore build: `rt_high` waits 12 ms for the lock (red) while `rt_med` holds the CPU (green); the purple band marks the inversion.

![Semaphore build: rt_high blocked for 12 ms while rt_med runs](docs/img/timeline-semaphore.svg)

Mutex build with priority inheritance: `rt_low` is boosted for a moment, releases the lock, and `rt_high` waits only 23 µs.

![Mutex build: rt_high waits 23 us](docs/img/timeline-mutex.svg)

## How it works

1. `ci/install-qnx.sh` installs QNX SDP 8.0 on a Linux runner from myQNX credentials stored as GitHub secrets. The free licence is activated for the job and released on exit; logs mask the account email and licence key.
2. `ci/smoke-qemu.sh` builds the workloads with `qcc`, boots a QNX 8.0 x86_64 image (`mkqnximage`, QEMU with KVM), and runs each workload under `tracelogger -w` (wide mode records thread priorities). `traceprinter` decodes the trace on the target.
3. `rtcheck` (Python, no dependencies) parses the trace, rebuilds each thread's state timeline and which thread held each CPU, and checks the rules in `rules/*.toml`. It writes a Markdown table to the GitHub job summary and JUnit XML for test reporting, and exits non-zero on a violation.

## Build and run

- **QNX version:** QNX SDP 8.0 (QNX Everywhere, free non-commercial licence), baseline `com.qnx.qnx800`.
- **Target:** QNX 8.0 x86_64 image built with `mkqnximage --type=qemu --arch=x86_64`, run in QEMU 8.2 with KVM (2 CPUs, 1 GB).
- **Toolchain:** `qcc -Vgcc_ntox86_64` (GCC 12.2.0 from SDP 8.0); `rtcheck` needs only Python 3.11+.

### In GitHub Actions (what the demo uses)

1. Fork or copy this repository.
2. Add two repository secrets: `MYQNX_USER` and `MYQNX_PASSWORD` (your myQNX account with the free QNX Everywhere licence).
3. Push, or run the **QNX SDP setup check** workflow by hand. It installs SDP 8.0, builds `workloads/*.c`, boots QNX in QEMU, records a `tracelogger -w` trace of each workload, and runs `rtcheck`. Results: the job summary, and the `qnx-results` artifact (`*.trace`, `*.out`, JUnit `*.xml`).

### On your own Linux machine with SDP 8.0 installed

```bash
source ~/qnx800/qnxsdp-env.sh
qcc -Vgcc_ntox86_64 -O2 -o inversion workloads/inversion.c
mkdir vm && cd vm && mkqnximage --type=qemu --arch=x86_64 --ssh-ident=$HOME/.ssh/id_ed25519.pub --build --run=-h
# copy inversion, $QNX_TARGET/x86_64/usr/bin/traceprinter and libtraceparser.so* to the VM, then on the VM:
#   tracelogger -w -n 0 -s 4 -f /tmp/sem.kev & ./inversion sem 200
#   LD_LIBRARY_PATH=. ./traceprinter -f /tmp/sem.kev > /tmp/sem.trace
# back on the host:
python3 -m rtcheck sem.trace --rules rules/inversion.toml
```

`ci/smoke-qemu.sh` is the exact, tested sequence (bridge networking, ssh, trace decode).

## Where QNX is used

- `ci/install-qnx.sh`: headless install of QNX SDP 8.0 with `qnxsoftwarecenter_clt`, per-job licence activation and release.
- `ci/smoke-qemu.sh`: `qcc` builds, `mkqnximage` image, QEMU boot, `tracelogger -w` and `traceprinter` on the target.
- `workloads/inversion.c`: QNX `ThreadCtl(_NTO_TCTL_RUNMASK)` to pin threads, `SCHED_FIFO` priorities, POSIX semaphore vs `PTHREAD_PRIO_INHERIT` mutex.
- `rtcheck/trace.py`: parser for QNX kernel-trace events (`THREADY`, `THRUNNING`, `THSEM`, `THMUTEX`, `PROCTHREAD_NAME`, wide-mode priorities).

## Rules

```toml
[[thread]]
match = "inversion/rt_high$"   # regex on "process/thread"
max_ready_us = 200             # READY -> RUNNING
max_blocked_us = 3000          # one wait on a mutex, semaphore or condvar
max_inversion_us = 500         # lower-priority work on its CPU while it waited

[[thread]]
match = "^periodic/"           # a thread that should wake every 1 ms
period_us = 1000
max_jitter_us = 250            # each wake-to-wake interval within 1000 +/- 250 us
deadline_us = 500              # each job (wake-up to sleep again) within 0.5 ms
max_cpu_pct = 10               # share of the run spent on the CPU
```

On one QNX 8.0 QEMU run the 1 ms task in `workloads/periodic.c` passed all of these (worst jitter 86 µs, longest job 142 µs, 2.0% CPU). On another runner with a different host CPU, rtcheck caught the task actually waking every ~2 ms: 999 jitter violations, worst 1,080 µs, while its jobs stayed under 114 µs. That depends on the emulated timer, so CI reports the periodic check as a warning and gates only the inversion demo.

## Use it in your own workflow

rtcheck is also a GitHub Action. Capture a trace on your QNX target (`tracelogger -w`, decode with `traceprinter`), then:

```yaml
- uses: Emart29/qnx-rtcheck@v0.1.0
  with:
    trace: out/my-app.trace        # traceprinter output, plain or .gz
    rules: rtcheck.toml            # your timing rules
```

The step writes the results table to the job summary, JUnit XML to `rtcheck.xml` and a timeline of the worst case to `rtcheck-worst.svg`, and fails on a violation. `expect: fail` turns it round for builds that are meant to be caught. `.github/workflows/action-selftest.yml` runs the action on the recorded traces in `examples/traces/` on every push, so the action itself is tested without a QNX licence.

## Run it on your own trace

```bash
python3 -m rtcheck my.trace --summary                      # latency table, every thread
python3 -m rtcheck my.trace --rules rules.toml --junit rtcheck.xml
python3 -m rtcheck my.trace --rules rules.toml --svg worst.svg   # timeline of the worst case
```

`my.trace` is `traceprinter` output from `tracelogger -w`.

Built for the QNX Global Hackathon 2026.
