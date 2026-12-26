#!/usr/bin/env python3
"""ALYDAS-1081. `phase N start` is refused while an earlier phase is still
running or blocked, naming that phase and what it still needs (criterion 1);
a refused start writes, sends and commits nothing (criterion 2); and the
order the ALYDAS-1011 run took, Gate 6's close refused then Phase 7 started,
is refused (criterion 3).

  python3 -m unittest test_phase_order -v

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

FORCED = "test: an earlier phase closed by hand"


class PhaseOrderCase(ScratchRunCase):
    def ledger_path(self):
        return sorted(glob.glob(os.path.join(self.root, "boards", "*-scratch.json")))[-1]

    def board(self):
        with open(self.ledger_path(), encoding="utf-8") as f:
            return json.load(f)

    def phase(self, n):
        return next(p for p in self.board()["phases"] if p["n"] == n)

    def events(self):
        path = self.ledger_path()[:-5] + ".events.jsonl"
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def ok(self, *args, env=None):
        out = self.run_pipeline(*args, env=env)
        self.assertEqual(out.returncode, 0, f"{args}: {out.stdout}{out.stderr}")
        return out

    def close_through(self, last, env=None):
        """Phases 0 to `last` started and closed by hand, as a case about a later phase needs."""
        for n in range(0, last + 1):
            self.ok("phase", "scratch", str(n), "start", env=env)
            self.ok("phase", "scratch", str(n), "done", "--force", FORCED, env=env)

    def gate_six_as_1011_left_it(self, env=None):
        """Gate 6 running with a plain line, step 1 done, step 2 doing, steps 3
        and 4 to do, and no residuals doc. Like the 1011 run at 11:58:02, not
        the same: it had its residuals doc and steps 2 to 4 to do (Gate 8, F5).
        Either way Gate 6's close is refused, which is the order replayed."""
        self.close_through(5, env=env)
        self.ok("phase", "scratch", "6", "start", env=env)
        self.ok("note", "scratch", "6", "--plain", "I broke the new rules 26 ways.", env=env)
        self.ok("step", "scratch", "6", "1", "done", "--sub", "listed the guards", env=env)

    # ---------- criterion 1 ----------

    def test_a_running_earlier_phase_refuses_the_start_and_says_what_it_needs(self):
        self.init_scratch("--hold", "none")
        self.gate_six_as_1011_left_it()
        out = self.run_pipeline("phase", "scratch", "7", "start")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        err = out.stderr
        self.assertIn("phase 7 cannot start", err)
        self.assertIn("Gate 6 (Break the guards) is still running", err)
        self.assertIn("step 3 is still to do (Check each test goes red, then put the code back)", err)
        self.assertIn("step 4 is still to do (Guard any gap that was found)", err)
        self.assertIn("the residuals doc is missing", err)
        self.assertNotIn("step 2 is still to do", err, "the step being done is not one the phase still needs")
        self.assertIn("phase scratch 6 done", err)
        self.assertIn('--force "reason"', err)
        self.assertEqual(self.phase(7)["status"], "pending")

    def test_any_earlier_phase_counts_not_only_the_one_before(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        out = self.run_pipeline("phase", "scratch", "3", "start")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Phase 0 (Frame) is still running", out.stderr)
        self.assertIn("it has no plain line", out.stderr)
        self.assertIn("phase scratch 0 done", out.stderr)

    def test_a_blocked_earlier_phase_refuses_the_start_leading_with_its_reason(self):
        self.init_scratch("--hold", "none")
        self.close_through(3)
        self.ok("phase", "scratch", "4", "start")
        self.ok("phase", "scratch", "4", "blocked", "--note", "claim 3 not confirmed; waiting on a ruling")
        out = self.run_pipeline("phase", "scratch", "5", "start")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Gate 4 (Verify the brief) is still blocked", out.stderr)
        self.assertIn("it was blocked: claim 3 not confirmed; waiting on a ruling", out.stderr)
        self.assertLess(out.stderr.index("it was blocked"), out.stderr.index("it has no plain line"))
        self.assertEqual(self.phase(5)["status"], "pending")

    def test_closed_or_never_started_earlier_phases_let_the_start_through(self):
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        self.ok("phase", "scratch", "1", "start")
        self.ok("phase", "scratch", "1", "failed", "--note", "the idea did not hold")
        self.ok("phase", "scratch", "2", "skipped", "--note", "nothing to show")
        # Phase 3 never started: pending is not open.
        self.ok("phase", "scratch", "4", "start")
        self.assertEqual(self.phase(4)["status"], "active")

    def test_force_starts_anyway_and_the_board_records_it(self):
        self.init_scratch("--hold", "none")
        self.gate_six_as_1011_left_it()
        self.ok("phase", "scratch", "7", "start", "--force", "the person ruled Gate 6 can wait")
        self.assertEqual(self.phase(7)["status"], "active")
        self.assertEqual(self.phase(7).get("forced"), "the person ruled Gate 6 can wait")

    def test_restarting_the_open_phase_and_starting_an_earlier_one_both_pass(self):
        self.init_scratch("--hold", "none")
        self.close_through(5)
        self.ok("phase", "scratch", "6", "start")
        self.ok("phase", "scratch", "6", "start")
        self.ok("phase", "scratch", "5", "start")
        self.assertEqual(self.phase(5)["status"], "active")
        # The later phase now waits on the reopened one.
        out = self.run_pipeline("phase", "scratch", "6", "start")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Phase 5 (Dispatch) is still running", out.stderr)

    def test_a_phase_with_no_number_in_a_hand_edited_ledger_is_passed_over(self):
        """Found by the suite: a ledger whose phases carry odd values made the
        check compare None with a number and crash."""
        self.init_scratch("--hold", "none")
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        run = self.board()
        run["phases"].append({"n": None, "status": "active", "name": "odd"})
        run["phases"].append({"n": True, "status": "active", "name": "odder"})
        with open(self.ledger_path(), "w", encoding="utf-8") as f:
            json.dump(run, f)
        out = self.run_pipeline("phase", "scratch", "1", "start")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_a_desk_started_run_is_never_offered_force(self):
        """Gate 8, F1. A desk-started run has nobody to rule with --force
        (ALYDAS-1029, K-1), so the refusal names only the close, and for Gate 4
        held up by a NOT CONFIRMED verdict, --ruled or a hold, as `phase 4 done`
        itself does there."""
        machine = {RUN_START_VARIABLE: "s1"}
        self.init_scratch("--hold", "none")
        self.close_through(3, env=machine)
        self.ok("phase", "scratch", "4", "start", env=machine)
        plans = os.path.join(self.root, "plans")
        os.makedirs(plans, exist_ok=True)
        with open(os.path.join(plans, "2026-09-13-scratch.md"), "w", encoding="utf-8") as f:
            f.write("# Plan\n\n## Brief verification\n\n| 1 | a claim | NOT CONFIRMED | read it |\n")
        out = self.run_pipeline("phase", "scratch", "5", "start", env=machine)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertNotIn("--force", out.stderr)
        self.assertIn('phase scratch 4 done --ruled "', out.stderr)
        self.assertIn("hold scratch 4", out.stderr)
        # Any other open phase: close it, and nothing about --force.
        self.ok("phase", "scratch", "4", "done", "--force", FORCED)
        self.ok("phase", "scratch", "5", "start", env=machine)
        out = self.run_pipeline("phase", "scratch", "6", "start", env=machine)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertNotIn("--force", out.stderr)
        self.assertIn("Close it with phase scratch 5 done.", out.stderr)
        # Outside a desk-started run, --force is still offered.
        out = self.run_pipeline("phase", "scratch", "6", "start")
        self.assertIn('--force "reason"', out.stderr)

    def test_a_holding_phase_keeps_the_hold_refusal(self):
        self.init_scratch()
        self.ok("phase", "scratch", "0", "start")
        self.ok("phase", "scratch", "0", "done", "--force", FORCED)
        self.ok("phase", "scratch", "1", "start")
        self.ok("phase", "scratch", "1", "done", "--force", FORCED)
        self.ok("phase", "scratch", "2", "start")
        out = self.run_pipeline("phase", "scratch", "3", "start")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("hold scratch 2", out.stderr)
        self.assertNotIn("is still running", out.stderr)

    # ---------- criterion 2 ----------

    def assert_refused_start_leaves_everything(self, env):
        origin = self.repo_with_origin()
        self.on_a_feature_branch(origin, branch="work-desk-S8")
        self.git("push", "-q", "-u", "origin", "work-desk-S8")
        self.init_scratch("--hold", "none")
        with Listener() as desk:
            env = dict(env, **{URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n"})
            self.gate_six_as_1011_left_it(env=env)
            self.assertTrue(desk.requests, "the setup itself beats, so the desk is live")
            # Gate 6, M12: a commit origin does not have yet, so a refusal that
            # pushed would move origin's branch and be seen.
            self.commit("not-pushed-yet.txt")
            desk.clear()
            with open(self.ledger_path(), "rb") as f:
                ledger = f.read()
            events = self.events()
            head = self.git("rev-parse", "HEAD")
            status = self.git("status", "--porcelain")
            remote = self.origin_refs(origin)
            out = self.run_pipeline("phase", "scratch", "7", "start", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertEqual(desk.requests, [], "a refused start sends nothing to the desk")
        with open(self.ledger_path(), "rb") as f:
            self.assertEqual(f.read(), ledger, "the ledger is byte for byte as it was")
        self.assertEqual(self.events(), events, "no event is written")
        self.assertEqual(self.git("rev-parse", "HEAD"), head, "no commit is made")
        self.assertEqual(self.git("status", "--porcelain"), status, "nothing is staged or changed")
        self.assertEqual(self.origin_refs(origin), remote, "nothing is pushed")

    def test_a_refused_start_writes_sends_and_commits_nothing(self):
        self.assert_refused_start_leaves_everything({})

    def test_a_refused_start_in_a_desk_started_run_commits_nothing(self):
        """A desk-started run commits its board files at every phase event."""
        self.assert_refused_start_leaves_everything({RUN_START_VARIABLE: "s1"})

    # ---------- criterion 3 ----------

    def test_the_1011_order_is_refused(self):
        """ALYDAS-1011 at 11:58:02: Gate 6's close refused for steps still to
        do, then Phase 7 started 0.2 s later. Now the start is refused too."""
        self.init_scratch("--hold", "none")
        self.gate_six_as_1011_left_it()
        close = self.run_pipeline("phase", "scratch", "6", "done")
        self.assertEqual(close.returncode, 2, close.stdout + close.stderr)
        self.assertIn("phase 6 cannot close", close.stderr)
        start = self.run_pipeline("phase", "scratch", "7", "start")
        self.assertEqual(start.returncode, 2, start.stdout + start.stderr)
        self.assertIn("Gate 6 (Break the guards) is still running", start.stderr)
        self.assertEqual(self.phase(6)["status"], "active")
        self.assertEqual(self.phase(7)["status"], "pending")
        last = [e["event"] for e in self.events() if e["phase"] in (6, 7)][-1]
        self.assertEqual(last, "check", "the log ends at Gate 6's refused close")
        self.assertFalse(any(e["phase"] == 7 for e in self.events()), "Phase 7 never started")


if __name__ == "__main__":
    unittest.main()
