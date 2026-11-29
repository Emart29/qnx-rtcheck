# Changelog

## v0.1.0 (2026-11-29)

First release.

- **CI on real QNX 8.0:** installs QNX SDP 8.0 on a GitHub runner from myQNX secrets (licence activated per job, released on exit, account details masked in logs), builds the workloads with `qcc`, boots a QNX 8.0 x86_64 image in QEMU with KVM and records kernel traces with `tracelogger -w`.
- **rtcheck checks:** READY to RUNNING latency, time blocked on a mutex, semaphore or condvar, priority inversion (lower-priority work on the waiting thread's CPU, with the thread responsible), period jitter, missed deadlines (wake-up to sleep) and CPU use.
- **Reports:** Markdown table in the GitHub job summary, JUnit XML, and `--svg`, a timeline of the worst case.
- **GitHub Action:** `uses: Emart29/qnx-rtcheck@v0.1.0` with `trace` and `rules`; `expect: fail` for builds that must be caught. Self-tested on recorded QNX traces in `examples/traces/`.
- **Demo:** priority inversion with a plain semaphore (caught: 40 lock waits up to 12 ms, mostly `rt_med`) and with a priority-inheritance mutex (passes: 23 µs); a 1 ms periodic task (jitter 86 µs, longest job 142 µs, 2% CPU).
- **Codelab:** `docs/TUTORIAL.md`.
