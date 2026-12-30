"""ALYDAS-1154. A run's cost is its own share of the session.

Claude Code writes one bill for a whole session (`cost-state`). A run sends
that bill as its exact cost only when the session spent nothing outside the
run's windows: no main message, no compaction or recap share, and no helper
whose first stamped line falls outside every one of its phases. Otherwise the
run sends its own recount, which the desk shows as "at least".

Two runs in one session are two `compute_usage` calls over one transcript,
each with its own phase windows (`two_runs`). Every bill line here comes after
the last message and names no unknown model, so on the code before this item
each run reached the exact path and sent the whole bill.

Prices are the list table's, per million tokens: opus 5.5 is 4 in, 0.20 cache
read, 20 out. `bill` prices its tokens at that list price, so the session's
calibrated rate is the list price too.

  python3 -m unittest test_run_share -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline  # noqa: E402
from test_cost import message, usage  # noqa: E402
from test_run_cost_counts import OPUS, Runs, at, bill, compaction  # noqa: E402

# Run A works from 00:00 to 00:30, run B from 00:31 to 01:00.
RUN_A = ((at(0), at(30)),)
RUN_B = ((at(31), at(60)),)


class RunShareCase(Runs):

    def two_runs(self):
        """The two runs of one session, each counted over its own windows."""
        return self.run_of(*RUN_A), self.run_of(*RUN_B)

    def session_of_two_runs(self):
        """m1 ($2.00) in run A, m2 ($1.00) in run B, the bill ($3.00) last."""
        self.write_transcript([
            message(OPUS, usage(output=100_000), "m1", at(10)),
            message(OPUS, usage(output=50_000), "m2", at(40)),
            bill(output=150_000),
        ])
        return bill(output=150_000)["totalCostUSD"]

    # Criterion 4.

    def test_two_runs_in_one_ended_session_neither_sends_the_bill(self):
        whole = self.session_of_two_runs()
        for name, run in zip("AB", self.two_runs()):
            with self.subTest(run=name):
                cost, exact = pipeline.beat_cost(run)
                self.assertIs(exact, False)
                self.assertNotAlmostEqual(cost, whole, places=2)

    def test_each_of_two_runs_sends_its_own_recount_as_at_least(self):
        self.session_of_two_runs()
        a, b = self.two_runs()
        self.assertEqual(pipeline.beat_cost(a), (2.0, False))
        self.assertEqual(pipeline.beat_cost(b), (1.0, False))

    # Criterion 6.

    def test_a_run_whose_session_did_nothing_else_sends_the_bill_as_exact(self):
        """Two phases holding every main message, a helper and a compaction
        whose share the bill carries: all of it inside the run."""
        whole = bill(read=1_400_000, output=160_000)
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=100_000), "m1", at(10)),
            compaction(at(20), 400_000),
            message(OPUS, usage(output=50_000), "m2", at(40)),
            whole,
        ])
        self.write_subagent("a1", [{"type": "attachment", "timestamp": at(12)},
                                   message(OPUS, usage(output=10_000), "s1", at(15))])
        run = self.run_of((at(0), at(30)), (at(31), at(60)))
        self.assertEqual(run["telemetry"]["agents"], 1)
        self.assertGreater(run["telemetry"].get("unwritten_usd", 0), 0)
        self.assertEqual(pipeline.beat_cost(run), (round(whole["totalCostUSD"], 2), True))

    # Criterion 6, the other edges: one run with phases 00:05-00:30 and
    # 00:35-01:00, and one thing the session spent outside them.

    SPANS = ((at(5), at(30)), (at(35), at(60)))

    def assert_not_the_bill(self, lines, whole):
        self.write_transcript(lines + [whole])
        cost, exact = pipeline.beat_cost(self.run_of(*self.SPANS))
        self.assertIs(exact, False)
        self.assertNotAlmostEqual(cost, round(whole["totalCostUSD"], 2), places=2)

    def test_a_message_before_the_first_phase_starts_keeps_the_bill_from_being_exact(self):
        self.assert_not_the_bill([message(OPUS, usage(output=10_000), "m0", at(2)),
                                  message(OPUS, usage(output=100_000), "m1", at(10))],
                                 bill(output=110_000))

    def test_a_message_between_two_phases_keeps_the_bill_from_being_exact(self):
        self.assert_not_the_bill([message(OPUS, usage(output=100_000), "m1", at(10)),
                                  message(OPUS, usage(output=10_000), "m2", at(32)),
                                  message(OPUS, usage(output=50_000), "m3", at(40))],
                                 bill(output=160_000))

    def test_a_compaction_outside_every_window_keeps_the_bill_from_being_exact(self):
        self.assert_not_the_bill([message(OPUS, usage(read=1_000_000, output=100_000), "m1", at(10)),
                                  compaction(at(32), 400_000),
                                  message(OPUS, usage(output=50_000), "m2", at(40))],
                                 bill(read=1_400_000, output=150_000))

    def test_a_helper_whose_first_line_is_outside_keeps_the_bill_from_being_exact(self):
        """Its first stamped line is before the run; its one message is inside
        phase 0, so a rule that read the helper's first message would miss it."""
        self.write_subagent("a1", [{"type": "attachment", "timestamp": at(2)},
                                   message(OPUS, usage(output=10_000), "s1", at(10))])
        self.assert_not_the_bill([message(OPUS, usage(output=100_000), "m1", at(12))],
                                 bill(output=110_000))

    def test_a_helper_whose_first_line_is_between_two_phases_keeps_the_bill_from_being_exact(self):
        """Gate 8, R-F2. Between phases a helper has a home (the phase that ended
        before it) but is outside every span, so the run does not take it."""
        self.write_subagent("a1", [{"type": "attachment", "timestamp": at(32)},
                                   message(OPUS, usage(output=10_000), "s1", at(40))])
        self.assert_not_the_bill([message(OPUS, usage(output=100_000), "m1", at(12))],
                                 bill(output=110_000))

    # Criterion 1.

    def test_two_runs_in_one_session_add_up_to_no_more_than_the_bill(self):
        whole = self.session_of_two_runs()
        a, b = self.two_runs()
        self.assertLessEqual(a["telemetry"]["cost_usd"] + b["telemetry"]["cost_usd"], whole)
        self.assertLessEqual(pipeline.beat_cost(a)[0] + pipeline.beat_cost(b)[0], whole)

    # Criterion 2.

    def test_a_compaction_outside_both_runs_windows_is_counted_for_neither(self):
        """m1 in run A, m2 in run B, a compaction at 00:30:30 between them. The
        bill holds 2k output tokens nobody wrote, all of it the compaction's
        share: $0.04. Output alone, so the session's one calibrated rate is
        the list price for every token here."""
        self.write_transcript([
            message(OPUS, usage(output=10_000), "m1", at(10)),
            compaction(at(30, 30), 400_000),
            message(OPUS, usage(output=5_000), "m2", at(40)),
            bill(output=17_000),
        ])
        a, b = self.two_runs()
        for name, run, out, cost in (("A", a, 10_000, 0.20), ("B", b, 5_000, 0.10)):
            with self.subTest(run=name):
                self.assertEqual(run["telemetry"]["tokens"]["output"], out)
                self.assertAlmostEqual(run["telemetry"]["cost_usd"], cost, places=2)
        # The control: a run whose window holds the marker counts the share.
        both = self.run_of((at(0), at(60)))["telemetry"]
        self.assertEqual(both["tokens"]["output"], 17_000)
        self.assertAlmostEqual(both["cost_usd"], 0.34, places=2)

if __name__ == "__main__":
    unittest.main()
