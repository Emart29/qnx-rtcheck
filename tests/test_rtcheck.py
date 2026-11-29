"""Unit tests for rtcheck on a small hand-written trace (1 cycle = 1 ns)."""
import unittest

from rtcheck.check import Rule, check
from rtcheck.trace import parse, timelines

HEADER = """ -- HEADER FILE INFORMATION --
  TRACE_CYCLES_PER_SEC:: 1000000000
 -- KERNEL EVENTS --
"""

def ev(t, cpu, name, pid, tid, prio):
    return f"t:0x{t:x} CPU:{cpu:02d} THREAD          :{name:<18} pid:{pid} tid:{tid} priority:{prio} policy:2\n"

# pid 7: tid 1 = high (30), tid 2 = med (20), tid 3 = low (10), all on CPU 0.
TRACE = HEADER + """t:0x0 CPU:00 PROCESS         :PROCCREATE_NAME
                      ppid:1
                       pid:7
                      name:./demo
t:0x0 CPU:00 PROCESS         :PROCTHREAD_NAME
                       pid:7
                       tid:1
                      name:rt_high
""" + "".join([
    ev(1000, 0, "THRUNNING", 7, 3, 10),    # low runs, takes the semaphore
    ev(2000, 0, "THREADY", 7, 1, 30),      # high wakes
    ev(2050, 0, "THRUNNING", 7, 1, 30),    # ... and runs after 50 ns
    ev(3000, 0, "THSEM", 7, 1, 30),        # high blocks on the semaphore
    ev(3000, 0, "THRUNNING", 7, 2, 20),    # med runs instead: inversion
    ev(9000, 0, "THRUNNING", 7, 3, 10),    # low runs, releases
    ev(9500, 0, "THREADY", 7, 1, 30),      # high unblocked
    ev(9600, 0, "THRUNNING", 7, 1, 30),
    ev(10000, 0, "THNANOSLEEP", 7, 1, 30),
])


class RtcheckTest(unittest.TestCase):
    def setUp(self):
        self.tr = parse(TRACE)

    def test_parse(self):
        self.assertEqual(self.tr.cycles_per_sec, 1_000_000_000)
        self.assertEqual(self.tr.thread_label(7, 1), "demo/rt_high")
        self.assertEqual(self.tr.thread_label(7, 2), "demo/2")

    def test_timeline(self):
        ivs = timelines(self.tr)[(7, 1)]
        self.assertEqual([i.state for i in ivs], ["ready", "running", "semaphore", "ready", "running", "sleep"])

    def test_rules(self):
        st = check(self.tr, [Rule(match="rt_high", max_ready_us=0.08, max_blocked_us=5, max_inversion_us=1)])[0]
        f = {x.metric: x for x in st.findings}
        self.assertEqual(f["ready latency"].count, 1)          # 0.1 us > 0.08 us once
        self.assertAlmostEqual(f["blocked on lock"].worst_us, 6.5)
        self.assertEqual(f["blocked on lock"].count, 1)
        inv = f["priority inversion"]
        self.assertAlmostEqual(inv.worst_us, 6.5)              # med 6.0 us + low 0.5 us
        self.assertIn("demo/2", inv.detail)                    # mostly med

    def test_pass(self):
        st = check(self.tr, [Rule(match="rt_high", max_blocked_us=10, max_inversion_us=10)])[0]
        self.assertTrue(all(x.ok for x in st.findings))

    def test_svg(self):
        from rtcheck.__main__ import timeline
        st = check(self.tr, [Rule(match="rt_high", max_blocked_us=5, max_inversion_us=1)])
        svg = timeline(self.tr, st, "demo")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("demo/rt_high", svg)
        self.assertIn("priority inversion 6 us", svg)      # the failing inversion is the one drawn
        self.assertIn('fill="url(#hatch)"><title>', svg)    # hatched band where med ran


def periodic_trace(wakes_ns, job_ns=100_000):
    """One thread (pid 9) sleeping until each wake time, running job_ns, sleeping again."""
    out = [ev(0, 0, "THNANOSLEEP", 9, 1, 50)]
    for w in wakes_ns:
        out += [ev(w, 0, "THREADY", 9, 1, 50), ev(w + 1000, 0, "THRUNNING", 9, 1, 50),
                ev(w + job_ns, 0, "THNANOSLEEP", 9, 1, 50)]
    return parse(HEADER + "".join(out))


class PeriodicTest(unittest.TestCase):
    RULE = dict(match="^9/", period_us=1000, max_jitter_us=100, deadline_us=500, max_cpu_pct=20)

    def test_on_time(self):
        tr = periodic_trace([i * 1_000_000 for i in range(1, 11)])
        st = check(tr, [Rule(**self.RULE)])[0]
        self.assertTrue(all(f.ok for f in st.findings), [(f.metric, f.worst_us) for f in st.findings])
        self.assertAlmostEqual(st.cpu_pct, 9.9, places=0)

    def test_late_and_slow(self):
        wakes = [i * 1_000_000 for i in range(1, 11)]
        wakes[5] += 300_000                                   # one wake-up 300 us late
        tr = periodic_trace(wakes, job_ns=600_000)            # every job takes 600 us
        f = {x.metric: x for x in check(tr, [Rule(**self.RULE)])[0].findings}
        self.assertEqual(f["period jitter"].count, 2)          # the late interval and the one after
        self.assertAlmostEqual(f["period jitter"].worst_us, 300)
        self.assertEqual(f["missed deadline"].count, 9)        # 9 complete jobs, all 600 us
        self.assertEqual(f["CPU use (%)"].count, 1)


if __name__ == "__main__":
    unittest.main()
