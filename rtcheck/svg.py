"""Draw a per-thread timeline of a QNX trace window as a standalone SVG.

Each thread gets one lane. Colours: running = green, ready (wants the CPU) = amber,
waiting on a mutex/semaphore/condvar = red, other waits (sleep, reply, ...) = light grey.
Spans where a lower-priority thread ran while the checked thread waited are marked
with a hatched band above its lane.
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from .trace import Trace

COLOURS = {"running": "#2e9e4f", "ready": "#f0a020", "mutex": "#d43c3c",
           "semaphore": "#d43c3c", "condvar": "#d43c3c"}
OTHER = "#d9dde3"
LANE, GAP, LEFT, TOP, WIDTH = 22, 10, 170, 46, 1100


def render(tr: Trace, tl: dict, keys: list, start: int, end: int,
           title: str = "", marks: list | None = None) -> str:
    """keys: (pid, tid) lanes top to bottom; start/end in trace cycles;
    marks: (lane_index, start_cycle, end_cycle) bands to hatch (inversion)."""
    span = max(1, end - start)

    def x(t: int) -> float:
        return LEFT + (min(max(t, start), end) - start) * WIDTH / span

    h = TOP + len(keys) * (LANE + GAP) + 50
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{LEFT + WIDTH + 50}" height="{h}" '
           f'font-family="Helvetica,Arial,sans-serif" font-size="12">',
           '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" '
           'patternTransform="rotate(45)"><rect width="3" height="6" fill="#7a2a9e"/></pattern></defs>',
           f'<rect width="100%" height="100%" fill="#ffffff"/>',
           f'<text x="{LEFT}" y="20" font-size="14" font-weight="bold">{escape(title)}</text>']
    for i, key in enumerate(keys):
        y = TOP + i * (LANE + GAP)
        out.append(f'<text x="{LEFT - 8}" y="{y + LANE * 0.7:.1f}" text-anchor="end">'
                   f'{escape(tr.thread_label(*key))}</text>')
        out.append(f'<rect x="{LEFT}" y="{y}" width="{WIDTH}" height="{LANE}" fill="#f4f5f7"/>')
        for iv in tl.get(key, []):
            if iv.end <= start or iv.start >= end:
                continue
            w = x(iv.end) - x(iv.start)
            if w < 0.3:
                continue
            c = COLOURS.get(iv.state, OTHER)
            out.append(f'<rect x="{x(iv.start):.2f}" y="{y}" width="{w:.2f}" height="{LANE}" fill="{c}">'
                       f'<title>{escape(iv.state)} {tr.us(iv.end - iv.start):.1f} us</title></rect>')
    for lane, s, e in marks or []:
        y = TOP + lane * (LANE + GAP) - 7
        out.append(f'<rect x="{x(s):.2f}" y="{y}" width="{max(1.0, x(e) - x(s)):.2f}" height="5" '
                   f'fill="url(#hatch)"><title>lower-priority work ran while this thread waited</title></rect>')
    # time axis, 10 ticks
    ya = TOP + len(keys) * (LANE + GAP) + 4
    out.append(f'<line x1="{LEFT}" y1="{ya}" x2="{LEFT + WIDTH}" y2="{ya}" stroke="#555"/>')
    for k in range(11):
        t = start + span * k // 10
        xx = x(t)
        out.append(f'<line x1="{xx:.1f}" y1="{ya}" x2="{xx:.1f}" y2="{ya + 5}" stroke="#555"/>')
        out.append(f'<text x="{xx:.1f}" y="{ya + 18}" text-anchor="middle">'
                   f'{tr.us(t - tr.events[0].t) / 1000:.{2 if span < tr.cycles_per_sec * 0.02 else 1}f} ms</text>')
    lx, ly = LEFT, ya + 36
    for label, c in (("running", COLOURS["running"]), ("ready (wants CPU)", COLOURS["ready"]),
                     ("waiting on lock", COLOURS["mutex"]), ("other wait", OTHER)):
        out.append(f'<rect x="{lx}" y="{ly - 10}" width="12" height="12" fill="{c}"/>'
                   f'<text x="{lx + 16}" y="{ly}">{label}</text>')
        lx += 150
    out.append(f'<rect x="{lx}" y="{ly - 8}" width="24" height="6" fill="url(#hatch)"/>'
               f'<text x="{lx + 30}" y="{ly}">priority inversion</text>')
    out.append('</svg>')
    return "\n".join(out) + "\n"
