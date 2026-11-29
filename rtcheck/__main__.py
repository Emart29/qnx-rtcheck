"""rtcheck: timing checks for QNX kernel traces.

usage:
  python -m rtcheck TRACE.txt --rules rules.toml [--junit out.xml] [--markdown out.md]
  python -m rtcheck TRACE.txt --summary            # per-thread latency table, no rules

TRACE.txt is traceprinter output (plain or .gz) from a tracelogger capture (use -w for priorities).
Exit code: 0 all rules pass, 1 a rule failed, 2 bad input.
"""
from __future__ import annotations

import argparse
import gzip
import sys
import tomllib
from xml.sax.saxutils import escape

from .check import Rule, _running_by_cpu, check
from .svg import render
from .trace import parse, timelines


def load_rules(path: str) -> list[Rule]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return [Rule(**r) for r in data.get("thread", [])]


def markdown(name: str, stats) -> str:
    lines = [f"### rtcheck: {name}", "",
             "| Thread | Check | Limit | Worst | Violations | Result |",
             "|---|---|---|---|---|---|"]
    for st in stats:
        for f in st.findings:
            res = "pass" if f.ok else f"**FAIL** at {f.at_us / 1000:.1f} ms" + (f" ({f.detail})" if f.detail else "")
            u = "%" if f.metric.startswith("CPU") else " µs"
            lines.append(f"| {st.label} | {f.metric} | {f.limit_us:g}{u} | {f.worst_us:.1f}{u} | {f.count} | {res} |")
    lines += ["", "| Thread | Wake-ups | Ready p50 (µs) | p99 | max | Longest lock wait (µs) | CPU % |",
              "|---|---|---|---|---|---|---|"]
    for st in stats:
        lines.append(f"| {st.label} | {st.samples} | {st.ready_p50:.1f} | {st.ready_p99:.1f} | "
                     f"{st.ready_max:.1f} | {st.blocked_max:.1f} | {st.cpu_pct:.1f} |")
    return "\n".join(lines) + "\n"


def junit(name: str, stats) -> str:
    cases, fails = [], 0
    for st in stats:
        for f in st.findings:
            case = f'  <testcase classname="{escape(name)}" name="{escape(st.label)}: {escape(f.metric)}">'
            if not f.ok:
                fails += 1
                u = "%" if f.metric.startswith("CPU") else " us"
                case += (f'<failure message="{escape(f.metric)} worst {f.worst_us:.1f}{u} &gt; '
                         f'{f.limit_us:g}{u} ({f.count} times)">{escape(f.detail)}</failure>')
            cases.append(case + "</testcase>")
    return (f'<?xml version="1.0"?>\n<testsuite name="{escape(name)}" tests="{len(cases)}" '
            f'failures="{fails}">\n' + "\n".join(cases) + "\n</testsuite>\n")


def timeline(tr, stats, name: str) -> str:
    """SVG of the worst finding (failing ones first): the checked thread and its process's threads."""
    # failing runs: show the inversion; passing runs: show the longest lock wait
    fail_order = {"priority inversion": 2, "blocked on lock": 1}
    pass_order = {"blocked on lock": 2, "priority inversion": 1}
    cands = [(not f.ok, (fail_order if not f.ok else pass_order).get(f.metric, 0), f.worst_us, f, st)
             for st in stats for f in st.findings if f.t_end > f.t_start]
    *_, f, st = max(cands, key=lambda c: c[:3])
    tl = timelines(tr)
    me = next(k for k in tl if tr.thread_label(*k) == st.label)
    pad = max((f.t_end - f.t_start) // 2, int(tr.cycles_per_sec * 0.002)) + 1   # at least 2 ms each side
    start, end = f.t_start - pad, f.t_end + pad
    def prio(k):
        ps = [i.prio for i in tl[k] if i.prio is not None]
        return max(ps) if ps else -1
    lanes = sorted((k for k in tl if k[0] == me[0] and any(
        i.state == "running" and i.end > start and i.start < end for i in tl[k])), key=prio, reverse=True)
    if me not in lanes:
        lanes.insert(0, me)
    my_prio = prio(me)
    cpu = next((i.cpu for i in tl[me] if i.start <= f.t_start < i.end), 0)
    marks = [(lanes.index(me), max(s, f.t_start), min(e, f.t_end))
             for s, e, k, p in _running_by_cpu(tr).get(cpu, [])
             if k != me and p is not None and p < my_prio and e > f.t_start and s < f.t_end
             and not tr.thread_names.get(k, "").startswith("idle")]
    verdict = "FAIL" if not f.ok else "pass"
    title = (f"{name}: {st.label} {f.metric} {f.worst_us:.0f} us (limit {f.limit_us:g} us) {verdict}"
             f" at {f.at_us / 1000:.1f} ms")
    return render(tr, tl, lanes, start, end, title, marks)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rtcheck", description=__doc__.splitlines()[0])
    ap.add_argument("trace")
    ap.add_argument("--rules")
    ap.add_argument("--name", help="report name (default: trace file name)")
    ap.add_argument("--junit")
    ap.add_argument("--markdown")
    ap.add_argument("--summary", action="store_true", help="print a latency table for all threads")
    ap.add_argument("--svg", help="write a timeline of the worst case to this SVG file")
    a = ap.parse_args(argv)
    try:
        opener = gzip.open if a.trace.endswith(".gz") else open
        with opener(a.trace, "rt", encoding="utf-8", errors="replace") as fh:
            tr = parse(fh.read())
    except OSError as e:
        print(f"rtcheck: {e}", file=sys.stderr)
        return 2
    if not tr.events:
        print("rtcheck: no kernel events found (is this traceprinter output?)", file=sys.stderr)
        return 2
    name = a.name or a.trace.rsplit("/", 1)[-1]

    if a.summary or not a.rules:
        tl = timelines(tr)
        rows = []
        for key, ivs in tl.items():
            lat = sorted(tr.us(i.end - i.start) for i in ivs if i.state == "ready")
            if lat and not tr.thread_names.get(key, "").startswith("idle"):
                rows.append((lat[-1], tr.thread_label(*key), len(lat), lat[len(lat) // 2]))
        print(f"{'thread':40} {'wake-ups':>8} {'p50 us':>8} {'max us':>8}")
        for mx, lab, n, p50 in sorted(rows, reverse=True)[:25]:
            print(f"{lab[:40]:40} {n:8d} {p50:8.1f} {mx:8.1f}")
        return 0

    stats = check(tr, load_rules(a.rules))
    md = markdown(name, stats)
    print(md)
    if a.markdown:
        open(a.markdown, "a").write(md + "\n")
    if a.junit:
        open(a.junit, "w").write(junit(name, stats))
    if a.svg and stats:
        open(a.svg, "w").write(timeline(tr, stats, name))
    if not stats:
        print("rtcheck: no thread matched any rule", file=sys.stderr)
        return 2
    return 1 if any(not f.ok for st in stats for f in st.findings) else 0


if __name__ == "__main__":
    sys.exit(main())
