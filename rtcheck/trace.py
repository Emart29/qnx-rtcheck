"""Parse QNX traceprinter text output into events and per-thread timelines."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_EV = re.compile(r"^t:0x([0-9a-fA-F]+)\s+CPU:(\d+)\s+(\S+)\s*:(\S+)\s*(.*)$")
_KV = re.compile(r"([A-Za-z_][\w()]*)\s*[:=]\s*(\S+)")
_HDR = re.compile(r"^\s*(TRACE_[A-Z_]+)::\s*(.*)$")


@dataclass
class Event:
    t: int          # CPU cycles
    cpu: int
    cls: str        # THREAD, KER_CALL, PROCESS, ...
    name: str       # THREADY, THRUNNING, MSG_SENDV/11, ...
    args: dict = field(default_factory=dict)

    @property
    def base(self) -> str:
        return self.name.split("/", 1)[0]


@dataclass
class Trace:
    header: dict
    events: list[Event]
    cycles_per_sec: int
    proc_names: dict      # pid -> name
    thread_names: dict    # (pid, tid) -> name

    def us(self, cycles: int) -> float:
        return cycles * 1e6 / self.cycles_per_sec

    def thread_label(self, pid: int, tid: int) -> str:
        tn = self.thread_names.get((pid, tid))
        pn = self.proc_names.get(pid, str(pid)).rsplit("/", 1)[-1]
        return f"{pn}/{tn}" if tn and tn != pn else f"{pn}/{tid}"


def _num(v: str):
    try:
        return int(v, 0)
    except ValueError:
        return v


def parse(text: str) -> Trace:
    header: dict = {}
    events: list[Event] = []
    cur: Event | None = None
    for line in text.splitlines():
        m = _EV.match(line)
        if m:
            t, cpu, cls, name, rest = m.groups()
            cur = Event(int(t, 16), int(cpu), cls, name,
                        {k: _num(v) for k, v in _KV.findall(rest)})
            events.append(cur)
            continue
        h = _HDR.match(line)
        if h:
            header[h.group(1)] = h.group(2).strip()
            continue
        # continuation lines of multi-line events, e.g. "      name:/proc/boot/x"
        s = line.strip()
        if cur is not None and s and ":" in s and not s.startswith("--"):
            k, v = s.split(":", 1)
            cur.args[k.strip()] = _num(v.strip())
    cps = int(header.get("TRACE_CYCLES_PER_SEC", "0") or 0) or 1_000_000_000
    procs, threads = {}, {}
    for e in events:
        if e.base == "PROCCREATE_NAME" and "pid" in e.args:
            procs[e.args["pid"]] = str(e.args.get("name", ""))
        elif e.base == "PROCTHREAD_NAME" and "pid" in e.args:
            threads[(e.args["pid"], e.args.get("tid"))] = str(e.args.get("name", ""))
    events.sort(key=lambda e: e.t)
    return Trace(header, events, cps, procs, threads)


# Thread states that mean "waiting for something", and what for.
BLOCK_STATES = {
    "THMUTEX": "mutex", "THSEM": "semaphore", "THCONDVAR": "condvar",
    "THSEND": "send", "THREPLY": "reply", "THRECEIVE": "receive",
    "THNANOSLEEP": "sleep", "THSIGWAITINFO": "signal", "THJOIN": "join",
    "THINTR": "interrupt", "THWAITTHREAD": "waitthread", "THSTOPPED": "stopped",
}


@dataclass
class Interval:
    start: int
    end: int
    state: str          # "ready", "running" or a BLOCK_STATES value
    cpu: int = -1
    prio: int | None = None


def timelines(tr: Trace) -> dict:
    """(pid, tid) -> list[Interval], built from THREAD state-change events."""
    out: dict = {}
    last: dict = {}  # (pid,tid) -> (start, state, cpu, prio)
    for e in tr.events:
        if e.cls != "THREAD" or "pid" not in e.args or "tid" not in e.args:
            continue
        key = (e.args["pid"], e.args["tid"])
        b = e.base
        if b == "THRUNNING":
            state = "running"
        elif b == "THREADY":
            state = "ready"
        elif b in BLOCK_STATES:
            state = BLOCK_STATES[b]
        elif b in ("THDEAD", "THDESTROY"):
            state = None
        else:
            continue
        prio = e.args.get("priority", e.args.get("prio"))
        if key in last:
            s0, st0, c0, p0 = last[key]
            out.setdefault(key, []).append(Interval(s0, e.t, st0, c0, p0))
        if state is None:
            last.pop(key, None)
        else:
            last[key] = (e.t, state, e.cpu, prio if isinstance(prio, int) else None)
    end = tr.events[-1].t if tr.events else 0
    for key, (s0, st0, c0, p0) in last.items():
        out.setdefault(key, []).append(Interval(s0, end, st0, c0, p0))
    return out
