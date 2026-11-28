"""rtcheck: timing checks for QNX kernel traces.

usage:
  python -m rtcheck TRACE.txt --rules rules.toml [--junit out.xml] [--markdown out.md]
  python -m rtcheck TRACE.txt --summary            # per-thread latency table, no rules

TRACE.txt is traceprinter output from a tracelogger capture (use -w for priorities).
Exit code: 0 all rules pass, 1 a rule failed, 2 bad input.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from xml.sax.saxutils import escape

from .check import Rule, check
from .trace import parse, timelines


def load_rules(path: str) -> list[Rule]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return [Rule(**r) for r in data.get("thread", [])]


def markdown(name: str, stats) -> str:
    lines = [f"### rtcheck: {name}", "",
             "| Thread | Check | Limit (µs) | Worst (µs) | Violations | Result |",
             "|---|---|---|---|---|---|"]
    for st in stats:
        for f in st.findings:
            res = "pass" if f.ok else f"**FAIL** at {f.at_us / 1000:.1f} ms" + (f" ({f.detail})" if f.detail else "")
            lines.append(f"| {st.label} | {f.metric} | {f.limit_us:g} | {f.worst_us:.1f} | {f.count} | {res} |")
    lines += ["", "| Thread | Wake-ups | Ready p50 (µs) | p99 | max | Longest lock wait (µs) |",
              "|---|---|---|---|---|---|"]
    for st in stats:
        lines.append(f"| {st.label} | {st.samples} | {st.ready_p50:.1f} | {st.ready_p99:.1f} | "
                     f"{st.ready_max:.1f} | {st.blocked_max:.1f} |")
    return "\n".join(lines) + "\n"


def junit(name: str, stats) -> str:
    cases, fails = [], 0
    for st in stats:
        for f in st.findings:
            case = f'  <testcase classname="{escape(name)}" name="{escape(st.label)}: {escape(f.metric)}">'
            if not f.ok:
                fails += 1
                case += (f'<failure message="{escape(f.metric)} worst {f.worst_us:.1f} us &gt; '
                         f'{f.limit_us:g} us ({f.count} times)">{escape(f.detail)}</failure>')
            cases.append(case + "</testcase>")
    return (f'<?xml version="1.0"?>\n<testsuite name="{escape(name)}" tests="{len(cases)}" '
            f'failures="{fails}">\n' + "\n".join(cases) + "\n</testsuite>\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rtcheck", description=__doc__.splitlines()[0])
    ap.add_argument("trace")
    ap.add_argument("--rules")
    ap.add_argument("--name", help="report name (default: trace file name)")
    ap.add_argument("--junit")
    ap.add_argument("--markdown")
    ap.add_argument("--summary", action="store_true", help="print a latency table for all threads")
    a = ap.parse_args(argv)
    try:
        tr = parse(open(a.trace, encoding="utf-8", errors="replace").read())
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
    if not stats:
        print("rtcheck: no thread matched any rule", file=sys.stderr)
        return 2
    return 1 if any(not f.ok for st in stats for f in st.findings) else 0


if __name__ == "__main__":
    sys.exit(main())
