"""Check a QNX kernel trace against timing rules and report pass/fail."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .trace import Interval, Trace, timelines

SYNC_STATES = {"mutex", "semaphore", "condvar"}


@dataclass
class Rule:
    match: str                         # regex on "process/thread" label
    max_ready_us: float | None = None  # READY -> RUNNING latency
    max_blocked_us: float | None = None  # one wait on mutex/semaphore/condvar
    max_inversion_us: float | None = None  # lower-priority work run while blocked/ready
    priority: int | None = None        # used when the trace has no priorities
    period_us: float | None = None     # expected wake-up period (periodic threads)
    max_jitter_us: float | None = None  # |wake-to-wake interval - period|
    deadline_us: float | None = None   # wake-up to going back to sleep (one job)
    max_cpu_pct: float | None = None   # share of the trace window spent running


@dataclass
class Finding:
    rule: str
    thread: str
    metric: str
    limit_us: float
    worst_us: float
    at_us: float          # trace time of the worst case, from trace start
    count: int            # number of violations
    detail: str = ""
    t_start: int = 0      # worst case interval, trace cycles (for the timeline)
    t_end: int = 0

    @property
    def ok(self) -> bool:
        return self.count == 0


@dataclass
class ThreadStats:
    label: str
    samples: int = 0
    ready_p50: float = 0.0
    ready_p99: float = 0.0
    ready_max: float = 0.0
    blocked_max: float = 0.0
    inversion_max: float = 0.0
    cpu_pct: float = 0.0
    findings: list[Finding] = field(default_factory=list)


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def _running_by_cpu(tr: Trace) -> dict:
    """cpu -> list of (start, end, key, prio): who held each CPU, from THRUNNING
    events on that CPU (a CPU runs one thread until its next THRUNNING)."""
    out: dict = {}
    cur: dict = {}
    for e in tr.events:
        if e.cls != "THREAD" or e.base != "THRUNNING" or "pid" not in e.args:
            continue
        key = (e.args["pid"], e.args.get("tid"))
        prio = e.args.get("priority")
        if e.cpu in cur:
            s0, k0, p0 = cur[e.cpu]
            out.setdefault(e.cpu, []).append((s0, e.t, k0, p0))
        cur[e.cpu] = (e.t, key, prio if isinstance(prio, int) else None)
    end = tr.events[-1].t if tr.events else 0
    for c, (s0, k0, p0) in cur.items():
        out.setdefault(c, []).append((s0, end, k0, p0))
    return out


def _is_idle(tr: Trace, key) -> bool:
    return tr.thread_names.get(key, "").startswith("idle") or key[0] == 1 and key[1] <= 4


def check(tr: Trace, rules: list[Rule]) -> list[ThreadStats]:
    tl = timelines(tr)
    run = _running_by_cpu(tr)
    t0 = tr.events[0].t if tr.events else 0
    results = []
    for key, ivs in sorted(tl.items()):
        label = tr.thread_label(*key)
        for rule in rules:
            if not re.search(rule.match, label):
                continue
            st = ThreadStats(label)
            ready = [(tr.us(i.end - i.start), i) for i in ivs if i.state == "ready"]
            blocked = [(tr.us(i.end - i.start), i) for i in ivs if i.state in SYNC_STATES]
            lat = [d for d, _ in ready]
            st.samples = len(lat)
            st.ready_p50, st.ready_p99 = _pct(lat, 0.5), _pct(lat, 0.99)
            st.ready_max = max(lat, default=0.0)
            st.blocked_max = max((d for d, _ in blocked), default=0.0)

            def limit(metric, items, lim, detail=""):
                bad = [(d, i) for d, i in items if d > lim]
                worst = max(items, key=lambda x: x[0], default=(0.0, None))
                st.findings.append(Finding(
                    rule.match, label, metric, lim, worst[0],
                    tr.us(worst[1].start - t0) if worst[1] else 0.0, len(bad), detail,
                    worst[1].start if worst[1] else 0, worst[1].end if worst[1] else 0))

            if rule.max_ready_us is not None:
                limit("ready latency", ready, rule.max_ready_us)
            if rule.max_blocked_us is not None:
                limit("blocked on lock", blocked, rule.max_blocked_us)
            if rule.max_inversion_us is not None:
                inv = []
                for d, iv in ready + blocked:
                    my = iv.prio if iv.prio is not None else rule.priority
                    if my is None:
                        continue
                    lower = 0
                    culprits: dict = {}
                    # only the CPU the thread was waiting on: work on other CPUs
                    # did not delay it
                    for s, e, k2, p2 in run.get(iv.cpu, []):
                        if True:
                            if e <= iv.start or s >= iv.end or k2 == key or _is_idle(tr, k2):
                                continue
                            if p2 is not None and p2 < my:
                                ov = min(e, iv.end) - max(s, iv.start)
                                lower += ov
                                culprits[k2] = culprits.get(k2, 0) + ov
                    if lower:
                        top = max(culprits, key=culprits.get)
                        inv.append((tr.us(lower), iv, f"mostly {tr.thread_label(*top)}"))
                st.inversion_max = max((x[0] for x in inv), default=0.0)
                worst = max(inv, key=lambda x: x[0], default=None)
                limit("priority inversion", [(d, iv) for d, iv, _ in inv], rule.max_inversion_us,
                      worst[2] if worst else "")
            if ivs:
                run_c = sum(i.end - i.start for i in ivs if i.state == "running")
                st.cpu_pct = 100.0 * run_c / max(1, ivs[-1].end - ivs[0].start)
            # sleeps that ended in a wake-up (the trace may end while the thread sleeps)
            sleeps = [i for i in ivs[:-1] if i.state == "sleep"]
            if rule.period_us is not None and rule.max_jitter_us is not None:
                jit = [(abs(tr.us(b.end - a.end) - rule.period_us), b) for a, b in zip(sleeps, sleeps[1:])]
                limit("period jitter", jit, rule.max_jitter_us)
            if rule.deadline_us is not None:
                # job = from waking (end of a sleep) to the next sleep
                jobs = [(tr.us(b.start - a.end), Interval(a.end, b.start, "job", a.cpu, a.prio))
                        for a, b in zip(sleeps, sleeps[1:])]
                limit("missed deadline", jobs, rule.deadline_us)
            if rule.max_cpu_pct is not None:
                span = Interval(ivs[0].start, ivs[-1].end, "window") if ivs else None
                st.findings.append(Finding(rule.match, label, "CPU use (%)", rule.max_cpu_pct, st.cpu_pct,
                                           0.0, int(st.cpu_pct > rule.max_cpu_pct), "",
                                           span.start if span else 0, span.start if span else 0))
            results.append(st)
    return results
