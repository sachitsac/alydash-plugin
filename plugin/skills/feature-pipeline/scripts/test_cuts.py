#!/usr/bin/env python3
"""ALYDAS-1156, S1. A cost cut is switched on for a run by one recorded
setting: `init --cut <id>` writes the ledger's `cuts`, `set <slug> cuts` changes
it only before Phase 1 and never in a run started from the desk, every beat
carries it as `[{id, title}]`, `phase <n> start` prints the changed
instruction for the phases the cut touches, and `note <slug> 6 --breaks` keeps
Gate 6's count of breaks tried and missed for the report that judges a cut.

  python3 -m unittest test_cuts -v

Python 3.9+, stdlib only.
"""
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_heartbeat import (  # noqa: E402
    RUN_START_VARIABLE, TOKEN_VARIABLE, URL_VARIABLE, Listener, ScratchRunCase,
)

CUT = "reads-in-place"
TITLE = "Builders read a handful of files themselves"
FORCED = "test: an earlier phase closed by hand"


class CutsCase(ScratchRunCase):
    def ledger_path(self):
        found = sorted(glob.glob(os.path.join(self.root, "boards", "*-scratch.json")))
        return found[-1] if found else None

    def board(self):
        with open(self.ledger_path(), encoding="utf-8") as f:
            return json.load(f)

    def write_board(self, run):
        with open(self.ledger_path(), "w", encoding="utf-8") as f:
            json.dump(run, f)

    def raw(self):
        with open(self.ledger_path(), "rb") as f:
            return f.read()

    def events(self):
        with open(self.ledger_path()[:-5] + ".events.jsonl", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def ok(self, *args, env=None):
        out = self.run_pipeline(*args, env=env)
        self.assertEqual(out.returncode, 0, f"{args}: {out.stdout}{out.stderr}")
        return out

    def beat(self):
        """The body one write between boundaries sends to a recording desk."""
        with Listener() as desk:
            self.ok("log", "scratch", "a line", env={URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n"})
            bodies = desk.bodies()
        self.assertTrue(bodies, "the log line beats")
        return bodies[-1]

    def cut_lines(self, out):
        return [line for line in out.stdout.splitlines() if line.startswith("Cut ")]

    # ---------- init ----------

    def test_init_with_an_unknown_cut_exits_2_naming_the_known_ones_and_writes_nothing(self):
        out = self.run_pipeline("init", "scratch", "--title", "Scratch", "--goal", "A goal.",
                                "--date", "2026-09-13", "--cut", "skip-the-tests")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("skip-the-tests", out.stderr)
        self.assertIn(CUT, out.stderr, "the refusal names the cuts there are")
        self.assertIsNone(self.ledger_path(), "no ledger is written")

    def test_init_with_the_cut_records_it_logs_it_and_the_beat_carries_it(self):
        self.init_scratch("--cut", CUT)
        self.assertEqual(self.board()["cuts"], [CUT])
        named = [e for e in self.events() if CUT in (e.get("note") or "")]
        self.assertEqual(len(named), 1, self.events())
        self.assertEqual(self.beat()["cuts"], [{"id": CUT, "title": TITLE}])

    def test_init_without_a_cut_records_none_and_the_beat_says_so(self):
        self.init_scratch()
        self.assertEqual(self.board()["cuts"], [])
        self.assertEqual([e for e in self.events() if "cost cuts" in (e.get("note") or "")], [],
                         "a run without a cut logs nothing about cuts")
        self.assertEqual(self.beat()["cuts"], [])

    def test_init_with_the_same_cut_twice_records_it_once(self):
        self.init_scratch("--cut", CUT, "--cut", CUT)
        self.assertEqual(self.board()["cuts"], [CUT])

    def test_a_ledger_from_before_cuts_sends_no_key(self):
        self.init_scratch()
        run = self.board()
        del run["cuts"]
        self.write_board(run)
        self.assertNotIn("cuts", self.beat(), "a beat without the key leaves the run's stored value alone")

    def test_a_cut_named_twice_or_not_in_the_table_is_sent_once_or_not_at_all(self):
        """The desk refuses an id named twice in one beat, and knows no title
        for an id the table does not have."""
        self.init_scratch()
        run = self.board()
        run["cuts"] = [CUT, "gone-cut", CUT, 7]
        self.write_board(run)
        self.assertEqual(self.beat()["cuts"], [{"id": CUT, "title": TITLE}])

    def test_every_cut_fits_the_desk_s_bounds_for_one_entry(self):
        import pipeline
        self.assertLessEqual(len(pipeline.CUTS), pipeline.HEARTBEAT_BOUNDS["cuts"])
        for cut, spec in pipeline.CUTS.items():
            with self.subTest(cut=cut):
                self.assertTrue(pipeline.CUT_ID.fullmatch(cut), cut)
                self.assertLessEqual(len(cut), pipeline.CUT_BOUNDS["id"])
                self.assertTrue(1 <= len(spec["title"]) <= pipeline.CUT_BOUNDS["title"], spec["title"])

    # ---------- set ----------

    def test_set_with_an_unknown_cut_exits_2_naming_the_known_ones(self):
        self.init_scratch()
        before = self.raw()
        out = self.run_pipeline("set", "scratch", "cuts", f"{CUT},skip-the-tests")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("skip-the-tests", out.stderr)
        self.assertIn(CUT, out.stderr)
        self.assertEqual(self.raw(), before, "nothing is written")

    def test_set_before_phase_1_switches_a_cut_on_and_off(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("set", "scratch", "cuts", CUT)
        self.assertEqual(self.board()["cuts"], [CUT])
        named = [e for e in self.events() if e["event"] == "set" and CUT in (e.get("note") or "")]
        self.assertEqual(len(named), 1, self.events())
        self.ok("set", "scratch", "cuts", "none")
        self.assertEqual(self.board()["cuts"], [])

    def test_set_names_a_cut_once_and_reads_none_in_any_case(self):
        self.init_scratch("--hold", "none")
        self.ok("set", "scratch", "cuts", f"{CUT},{CUT}")
        self.assertEqual(self.board()["cuts"], [CUT])
        self.ok("set", "scratch", "cuts", "None")
        self.assertEqual(self.board()["cuts"], [])

    def test_set_once_phase_1_has_started_is_refused(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        self.ok("phase", "scratch", "1", "start")
        before = self.raw()
        out = self.run_pipeline("set", "scratch", "cuts", CUT)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Phase 1", out.stderr)
        self.assertEqual(self.raw(), before, "nothing is written")

    def test_set_once_a_later_phase_has_started_with_phase_1_pending_is_refused(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        self.ok("phase", "scratch", "2", "start", "--force", FORCED)
        self.assertEqual(next(p for p in self.board()["phases"] if p["n"] == 1)["status"], "pending")
        before = self.raw()
        out = self.run_pipeline("set", "scratch", "cuts", CUT)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Phase 2", out.stderr)
        self.assertEqual(self.raw(), before, "nothing is written")

    def test_set_in_a_run_started_from_the_desk_is_refused_logged_and_beaten(self):
        self.init_scratch()
        with Listener() as desk:
            env = {RUN_START_VARIABLE: "s1", URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n"}
            out = self.run_pipeline("set", "scratch", "cuts", CUT, env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertTrue(desk.requests, "the refusal is beaten so the run's page shows it")
        self.assertEqual(self.board()["cuts"], [], "the cuts are as the run started")
        refused = [e for e in self.events() if e["event"] == "refused"]
        self.assertEqual(len(refused), 1, self.events())
        self.assertIn("cut", refused[0]["note"])

    # ---------- phase start ----------

    def test_phase_start_prints_the_cut_only_for_the_phases_it_touches(self):
        self.init_scratch("--hold", "none", "--cut", CUT)
        import pipeline
        printed, closed = {}, {}
        for n in range(0, 7):
            out = self.ok("phase", "scratch", str(n), "start")
            printed[n] = self.cut_lines(out)
            closed[n] = self.cut_lines(self.ok("phase", "scratch", str(n), "done", "--force", FORCED))
        for n in (1, 3, 5):
            self.assertEqual(printed[n], [f"Cut {CUT}: {pipeline.CUTS[CUT]['instead']}"], f"phase {n}")
        for n in (0, 2, 4, 6):
            self.assertEqual(printed[n], [], f"phase {n}")
        self.assertEqual(closed, {n: [] for n in range(0, 7)}, "a phase's close prints no cut")

    def test_phase_start_prints_nothing_without_a_cut(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        self.assertEqual(self.cut_lines(self.ok("phase", "scratch", "1", "start")), [])

    # ---------- note 6 --breaks ----------

    def test_breaks_are_stored_on_phase_6(self):
        self.init_scratch()
        self.ok("note", "scratch", "6", "--breaks", "12/2")
        six = next(p for p in self.board()["phases"] if p["n"] == 6)
        self.assertEqual(six["breaks"], {"tried": 12, "missed": 2})
        measured = [e for e in self.events() if e["event"] == "measured"]
        self.assertEqual(len(measured), 1, self.events())
        self.assertIn("2 of 12", measured[0]["note"])

    def test_breaks_all_missed_or_none_tried_are_stored(self):
        self.init_scratch()
        for value, stored in (("3/3", {"tried": 3, "missed": 3}), ("0/0", {"tried": 0, "missed": 0})):
            with self.subTest(breaks=value):
                self.ok("note", "scratch", "6", "--breaks", value)
                six = next(p for p in self.board()["phases"] if p["n"] == 6)
                self.assertEqual(six["breaks"], stored)

    def test_breaks_that_do_not_add_up_or_sit_on_another_phase_are_refused(self):
        self.init_scratch()
        before = self.raw()
        for n, value in (("6", "2/3"), ("6", "x/1"), ("6", "-1/0"), ("6", "12"), ("5", "12/2")):
            with self.subTest(phase=n, breaks=value):
                out = self.run_pipeline("note", "scratch", n, "--breaks", value)
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertEqual(self.raw(), before, "nothing is written")


if __name__ == "__main__":
    unittest.main()
