"""ALYDAS-1107, 1108 and 1109. A run's cost and tokens count every call, in the
phase where it was made.

- 1109: a phase's tokens include its advisor calls, which Claude Code writes
  only in a message's `iterations`.
- 1108: a helper's messages are filed by their own time, not all at the
  helper's first stamped line, which is a line inherited from the session and
  can be hours older than the helper (903d7306: 22 helpers stamped 05:00:41,
  run 13 to 25 hours later). A helper still counts for the run it counted for
  before (Sachit's ruling M2, 2026-12-26), so a run's total does not move.
- 1107: compactions and away recaps are billed in `cost-state` but never
  written as messages. The billed tokens nothing wrote are added at those
  markers, and nowhere else.

Prices are worked out by hand from the list table, per million tokens: opus 5.5
is 4 in, 0.20 cache read, 20 out; fable 5.2 is 8 in, 40 out.

  python3 -m unittest test_run_cost_counts -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline  # noqa: E402
from test_cost import CostFixtures, SESSION, advised, message, usage  # noqa: E402

OPUS = "claude-opus-5-5"
FABLE = "claude-fable-5-2"


def at(minute, second=0):
    """A time on the fixtures' day, `minute` minutes after midnight."""
    return "2026-01-01T%02d:%02d:%02d.000Z" % (minute // 60, minute % 60, second)


def compaction(when, pre):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": when,
            "compactMetadata": {"trigger": "auto", "preTokens": pre, "postTokens": 1000}}


def recap(when):
    return {"type": "system", "subtype": "away_summary", "timestamp": when}


def bill(read=0, output=0, input=0, start=1):
    """A cost-state line for opus alone, its cost the list price of its tokens,
    so the session's calibrated rate is the list price."""
    cost = input * 4e-6 + read * 0.20e-6 + output * 20e-6
    return {"type": "cost-state", "sessionId": SESSION, "totalCostUSD": cost, "totalAPIDuration": 1000,
            "startTime": start,
            "modelUsage": {OPUS: {"inputTokens": input, "outputTokens": output, "cacheReadInputTokens": read,
                                  "cacheCreationInputTokens": 0, "costUSD": cost}}}


class Runs(CostFixtures):
    def run_of(self, *spans):
        """compute_usage over phases 0, 1, ... each from its (start, end)."""
        run = {"phases": [{"n": n, "name": "P%d" % n} for n in range(len(spans))]}
        events = []
        for n, (a, b) in enumerate(spans):
            events += [{"ts": a, "session": SESSION, "phase": n, "event": "start"},
                       {"ts": b, "session": SESSION, "phase": n, "event": "done"}]
        pipeline.compute_usage(run, events)
        return run

    def phase(self, run, n):
        return run["phases"][n]["telemetry"]


class AdvisorTokensCase(Runs):
    """1109."""

    def test_a_phase_with_one_advisor_call_shows_the_call_s_input_and_output(self):
        self.write_transcript([advised(OPUS, usage(input=10, read=1000, output=100), FABLE,
                                       usage(input=500, output=50), "m1", at(10))])
        run = self.run_of((at(0), at(60)))
        for where, t in (("phase", self.phase(run, 0)), ("run", run["telemetry"])):
            with self.subTest(where):
                self.assertEqual(t["tokens"]["input"], 510)
                self.assertEqual(t["tokens"]["output"], 150)
                self.assertEqual(t["tokens"]["cache_read"], 1000)

    def test_a_helper_s_advisor_call_is_in_its_phase_s_tokens(self):
        self.write_transcript([message(OPUS, usage(output=10), "main-1", at(5))])
        self.write_subagent("a1", [advised(OPUS, usage(output=100), FABLE, usage(input=500, output=50), "s1", at(10))])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"]["input"], 500)
        self.assertEqual(t["tokens"]["output"], 160)

    def test_a_phase_with_no_advisor_call_shows_the_same_tokens_as_before(self):
        self.write_transcript([message(OPUS, usage(input=10, read=1000, output=100), "m1", at(10))])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"], {"input": 10, "cache_write": 0, "cache_read": 1000, "output": 100})


class HelperByTimeCase(Runs):
    """1108. Phase 0 runs 00:00 to 01:00, phase 1 from 01:01 to 02:00."""

    SPANS = ((at(0), at(60)), (at(61), at(120)))

    def two_phase_helper(self):
        self.write_transcript([message(OPUS, usage(output=1_000), "main-1", at(1))])
        self.write_subagent("a1", [
            {"type": "attachment", "timestamp": at(2)},
            message(OPUS, usage(output=100_000), "s1", at(30)),
            advised(OPUS, usage(output=50_000), FABLE, usage(input=250_000, output=25_000), "s2", at(90)),
        ])

    def test_a_helper_that_spans_two_phases_has_each_call_in_its_own_phase(self):
        self.two_phase_helper()
        run = self.run_of(*self.SPANS)
        # Phase 0: main 0.001 * 20 = 0.02, s1 0.1 * 20 = 2.00. Phase 1: s2 0.05 * 20 = 1.00, advisor 0.25 * 8 + 0.025 * 40 = 3.00.
        self.assertAlmostEqual(self.phase(run, 0)["cost_usd"], 2.02, places=2)
        self.assertAlmostEqual(self.phase(run, 1)["cost_usd"], 4.00, places=2)
        self.assertEqual(self.phase(run, 1)["tokens"]["input"], 250_000)
        self.assertEqual(self.phase(run, 0)["tokens"]["output"], 101_000)

    def test_the_run_s_total_is_what_it_was_with_every_call_in_one_phase(self):
        self.two_phase_helper()
        split = self.run_of(*self.SPANS)["telemetry"]
        whole = self.run_of((at(0), at(120)))["telemetry"]
        self.assertAlmostEqual(split["cost_usd"], 6.02, places=2)
        self.assertAlmostEqual(split["cost_usd"], whole["cost_usd"], places=6)
        self.assertEqual(split["tokens"], whole["tokens"])
        self.assertEqual(split["agents"], 1)

    def test_the_helper_s_row_and_count_stay_where_it_joined(self):
        self.two_phase_helper()
        run = self.run_of(*self.SPANS)
        self.assertEqual(self.phase(run, 0)["agents"], 1)
        self.assertEqual(self.phase(run, 1)["agents"], 0)
        [row] = self.phase(run, 0)["agent_list"]
        self.assertAlmostEqual(row["cost_usd"], 6.00, places=2)

    def test_a_call_between_two_phases_goes_to_the_phase_that_ended_before_it(self):
        self.write_transcript([message(OPUS, usage(output=1_000), "main-1", at(1))])
        self.write_subagent("a1", [message(OPUS, usage(output=100_000), "s1", at(30)),
                                   message(OPUS, usage(output=50_000), "s2", at(60, 30))])
        run = self.run_of(*self.SPANS)
        self.assertAlmostEqual(self.phase(run, 0)["cost_usd"], 3.02, places=2)
        self.assertIsNone(self.phase(run, 1)["cost_usd"])
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 3.02, places=2)

    def test_a_call_in_two_overlapping_windows_is_counted_once(self):
        self.write_transcript([message(OPUS, usage(output=1_000), "main-1", at(1))])
        self.write_subagent("a1", [message(OPUS, usage(output=100_000), "s1", at(55))])
        run = self.run_of((at(0), at(60)), (at(50), at(120)))
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 2.02, places=2)
        self.assertAlmostEqual(self.phase(run, 1)["cost_usd"], 2.00, places=2)
        self.assertEqual(run["telemetry"]["agents"], 1)

    def test_a_call_in_phase_0_is_filed_in_phase_0_whichever_phase_its_helper_joined(self):
        """Phase 0 is a phase like any other, not "no phase"."""
        self.write_transcript([message(OPUS, usage(output=1_000), "main-1", at(1))])
        self.write_subagent("a1", [{"type": "attachment", "timestamp": at(90)},
                                   message(OPUS, usage(output=100_000), "s1", at(30))])
        run = self.run_of(*self.SPANS)
        self.assertAlmostEqual(self.phase(run, 0)["cost_usd"], 2.02, places=2)
        self.assertEqual(self.phase(run, 1)["agents"], 1)

    def test_a_helper_stays_in_the_run_its_first_line_puts_it_in(self):
        """M2. A helper counts for the run whose window holds its first stamped
        line, as before, though its calls are filed by their own time."""
        self.write_transcript([message(OPUS, usage(output=1_000), "main-1", at(1))])
        self.write_subagent("in", [{"type": "attachment", "timestamp": at(2)},
                                   message(OPUS, usage(output=100_000), "s1", at(90))])
        self.write_subagent("out", [{"type": "attachment", "timestamp": at(200)},
                                    message(OPUS, usage(output=100_000), "o1", at(90))])
        run = self.run_of(*self.SPANS)
        self.assertEqual(run["telemetry"]["agents"], 1)
        self.assertAlmostEqual(self.phase(run, 1)["cost_usd"] or 0, 2.00, places=2)
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 2.02, places=2)


class UnwrittenCallsCase(Runs):
    """1107. m1 reads 1M from cache and writes 10k: $0.40 at list price."""

    def test_a_compaction_s_billed_tokens_land_in_its_phase(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 400_000),
            bill(read=1_400_000, output=12_000),
        ])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        # The gap is 400k read and 2k out, so the phase's tokens are the bill's,
        # and priced at the bill's own rate the phase costs what the bill says.
        self.assertEqual(t["tokens"]["cache_read"], 1_400_000)
        self.assertEqual(t["tokens"]["output"], 12_000)
        self.assertAlmostEqual(t["cost_usd"], bill(read=1_400_000, output=12_000)["totalCostUSD"], places=2)

    def test_two_markers_split_the_gap_by_the_context_each_read_in_whole_tokens(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 3_000_000),
            recap(at(40)),  # reads the context m1 left: 1,000,000
            bill(read=1_400_001, output=10_000),
        ])
        run = self.run_of((at(0), at(30)), (at(31), at(60)))
        first, second = self.phase(run, 0)["tokens"], self.phase(run, 1)["tokens"]
        self.assertEqual(first.get("cache_read", 0) - 1_000_000 + second.get("cache_read", 0), 400_001)
        self.assertIsInstance(second.get("cache_read"), int)
        self.assertIn(second.get("cache_read"), (100_000, 100_001))
        self.assertEqual(run["telemetry"]["tokens"]["cache_read"], 1_400_001)

    def test_with_no_marker_nothing_is_added(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            bill(read=1_400_000, output=12_000),
        ])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"]["cache_read"], 1_000_000)
        self.assertEqual(t["tokens"]["output"], 10_000)

    def test_a_bill_below_what_was_written_adds_nothing(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 400_000),
            bill(read=500_000, output=5_000),
        ])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"]["cache_read"], 1_000_000)
        self.assertEqual(t["tokens"]["output"], 10_000)

    def test_nothing_is_added_after_the_last_bill_line(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            bill(read=1_000_000, output=10_000),
            compaction(at(20), 400_000),
            message(OPUS, usage(read=1_000_000, output=10_000), "m2", at(30)),
        ])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"]["cache_read"], 2_000_000)

    def test_a_resumed_segment_is_measured_against_its_own_lines(self):
        """`claude --resume` restarts the counters under a new startTime, so its
        first line is the resumed part alone."""
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            bill(read=1_000_000, output=10_000, start=1),
            message(OPUS, usage(read=200_000, output=1_000), "m2", at(30)),
            compaction(at(35), 300_000),
            bill(read=500_000, output=1_000, start=2),
        ])
        t = self.phase(self.run_of((at(0), at(60))), 0)
        self.assertEqual(t["tokens"]["cache_read"], 1_500_000)

    def test_a_marker_outside_every_phase_adds_to_none(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 400_000),
            bill(read=1_400_000, output=12_000),
        ])
        run = self.run_of((at(0), at(15)))
        self.assertEqual(run["telemetry"]["tokens"]["cache_read"], 1_000_000)


    def test_a_helper_s_written_tokens_are_not_counted_as_missing(self):
        """The bill counts the helpers too, so what they wrote comes off the gap."""
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 400_000),
            bill(read=1_900_000, output=12_000),
        ])
        self.write_subagent("a1", [message(OPUS, usage(read=500_000), "s1", at(12))])
        run = self.run_of((at(0), at(60)))
        self.assertEqual(run["telemetry"]["tokens"]["cache_read"], 1_900_000)

    def test_a_later_window_with_no_marker_adds_nothing_at_an_earlier_marker(self):
        self.write_transcript([
            message(OPUS, usage(read=1_000_000, output=10_000), "m1", at(10)),
            compaction(at(20), 400_000),
            bill(read=1_400_000, output=10_000),
            message(OPUS, usage(read=1_000_000, output=10_000), "m2", at(30)),
            bill(read=2_600_000, output=20_000),
        ])
        run = self.run_of((at(0), at(60)))
        self.assertEqual(run["telemetry"]["tokens"]["cache_read"], 2_400_000)

    def test_an_advisor_call_s_tokens_are_not_counted_as_missing(self):
        line = bill(read=1_400_000, output=100)
        line["modelUsage"][FABLE] = {"inputTokens": 500, "outputTokens": 50, "cacheReadInputTokens": 0,
                                     "cacheCreationInputTokens": 0, "costUSD": 500 * 8e-6 + 50 * 40e-6}
        self.write_transcript([
            advised(OPUS, usage(read=1_000_000, output=100), FABLE, usage(input=500, output=50), "m1", at(10)),
            compaction(at(20), 400_000),
            line,
        ])
        t = self.run_of((at(0), at(60)))["telemetry"]
        self.assertEqual(t["tokens"]["input"], 500)
        self.assertEqual(t["tokens"]["cache_read"], 1_400_000)


    def test_a_bill_that_lags_then_catches_up_adds_no_more_than_the_bill(self):
        """Gate 8, F1. A window that wrote more than its bill grew is the bill
        behind, not calls undone; when it catches up, only what the bill holds
        beyond everything written is added (802ae39b: $1,108.88 otherwise)."""
        self.write_transcript([
            message(OPUS, usage(read=1_000_000), "m1", at(10)),
            bill(read=1_000_000),
            message(OPUS, usage(read=1_000_000), "m2", at(20)),
            bill(read=1_100_000),
            compaction(at(30), 400_000),
            bill(read=2_100_000),
        ])
        t = self.run_of((at(0), at(60)))["telemetry"]
        self.assertEqual(t["tokens"]["cache_read"], 2_100_000)

    def test_missing_haiku_tokens_are_priced_at_the_bill_s_own_rate_not_the_long_tier(self):
        """Gate 8, F2. A window's gap is many short calls added up, so it is not
        one prompt over 100k tokens: it takes the session's calibrated rate."""
        haiku = "claude-haiku-5-5"
        short = 601_000 * 0.10e-6 + 100 * 0.50e-6
        line = bill(read=1_000_000)
        line["modelUsage"][haiku] = {"inputTokens": 601_000, "outputTokens": 100, "cacheReadInputTokens": 0,
                                     "cacheCreationInputTokens": 0, "costUSD": short}
        line["totalCostUSD"] += short
        self.write_transcript([
            message(OPUS, usage(read=1_000_000), "m1", at(10)),
            message(haiku, usage(input=1_000, output=100), "h1", at(11)),
            compaction(at(20), 400_000),
            line,
        ])
        t = self.run_of((at(0), at(60)))["telemetry"]
        self.assertEqual(t["tokens"]["input"], 601_000)
        self.assertAlmostEqual(t["cost_usd"], line["totalCostUSD"], places=2)


    def test_a_gap_left_unplaced_is_not_added_at_a_later_marker(self):
        """A window with no marker places nothing, and its gap does not wait
        for the next marker either: only the later window's own gap is added."""
        self.write_transcript([
            message(OPUS, usage(read=1_000_000), "m1", at(10)),
            bill(read=1_400_000),
            message(OPUS, usage(read=1_000_000), "m2", at(20)),
            compaction(at(30), 400_000),
            bill(read=2_500_000),
        ])
        t = self.run_of((at(0), at(60)))["telemetry"]
        self.assertEqual(t["tokens"]["cache_read"], 2_100_000)


if __name__ == "__main__":
    unittest.main()
