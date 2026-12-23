#!/usr/bin/env python3
"""ALYDAS-1029, wave 3 (S7): criteria 9 and 10 on the skill side.

Criterion 9. In a run started from the desk (ALYDASH_RUN_START set), Gate 4's
NOT CONFIRMED check no longer waits on a person who is not there: the run
rules on it itself (`phase <slug> 4 done --ruled "<ruling>"`), logged as one
decision, or holds it for a person (`hold <slug> 4` asks, naming the verdict).
A run not started from the desk is unchanged.

Criterion 10. In a desk-started run a phase event commits the run's board
files before its push, and `tick` (no slug) commits and pushes the live run's
board files, or an empty commit, once the last ledger commit is 8 minutes
old, so a long build phase is never mistaken for a dead run from git.

Every case runs `pipeline.py` as a real process in a scratch repository whose
origin is a bare repository under the case's own temp directory. Nothing here
can reach a real remote.

  python3 -m unittest test_wave3_1029 -v

Python 3.9+, stdlib only.
"""
import json
import os
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_heartbeat import (PIPELINE, PROXY_VARIABLES, RUN_START_VARIABLE, RUN_VARIABLES, TOKEN_VARIABLE,  # noqa: E402
                            URL_VARIABLE, WORK_ITEM_VARIABLE, HoldHelpers, ScratchRunCase, pipeline_module)

MACHINE = {RUN_START_VARIABLE: "start-1"}
BRANCH = "feature/alydas-135-s6"
BOARD_FILES = {"docs/boards/2026-09-13-scratch.json", "docs/boards/2026-09-13-scratch.html",
               "docs/boards/2026-09-13-scratch.events.jsonl"}
RULING = "Claim 3 is wrong as written; the run builds on the code as it is, and slice S2 is cut."
CLAIM = "the runner retries a failed push"
OLD = "2026-09-13T08:00:00+00:00"


class Wave3Case(HoldHelpers, ScratchRunCase):
    def on_a_branch(self):
        self.origin = self.repo_with_origin()
        self.on_a_feature_branch(self.origin)

    def init_here(self, *extra):
        """`init` with the branch the checkout is on, as a real run records it
        (init_scratch names another branch on purpose)."""
        out = self.run_pipeline("init", "scratch", "--title", "Scratch", "--goal", "A scratch run.",
                                "--date", "2026-09-13", "--hold", "none", *extra)
        self.assertEqual(out.returncode, 0, out.stderr)

    def ok(self, *args, env=None):
        out = self.run_pipeline(*args, env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out

    def events(self):
        return [json.loads(line) for line in self.events_text().splitlines() if line.strip()]

    def save_board(self, run):
        with open(os.path.join(self.root, "boards", "2026-09-13-scratch.json"), "w", encoding="utf-8") as f:
            json.dump(run, f, indent=1, ensure_ascii=False)


# ---------------------------------------------------------------- criterion 9

class RuledCase(Wave3Case):
    PLAN = os.path.join("plans", "2026-09-13-scratch.md")

    def plan(self, verdict):
        os.makedirs(os.path.join(self.root, "plans"), exist_ok=True)
        with open(os.path.join(self.root, self.PLAN), "w", encoding="utf-8") as f:
            f.write("# Plan\n\nThe first test is written first for each slice.\n\n## Brief verification\n\n"
                    "| # | Claim | Verdict |\n|---|---|---|\n| 1 | the board renders | CONFIRMED |\n"
                    f"| 3 | {CLAIM} | {verdict} |\n")

    def gate_4_ready(self, verdict="NOT CONFIRMED", ticked=True):
        self.on_a_branch()
        self.init_here()
        self.plan(verdict)
        self.ok("phase", "scratch", "4", "start")
        self.ok("note", "scratch", "4", "--plain", "Nine claims held; claim 3 did not.")
        if ticked:
            self.tick_steps(4)

    def close(self, *extra, env=MACHINE):
        return self.run_pipeline("phase", "scratch", "4", "done", *extra, env=env)

    def assertStillRunning(self):
        phase = self.board()["phases"][4]
        self.assertEqual(phase["status"], "active")
        self.assertFalse(phase.get("forced"))

    def assertNoWaitingWords(self, *texts):
        for text in (self.events_text(),) + texts:
            self.assertNotIn("waits on your decision", text)

    # ---- --ruled

    def test_ruled_closes_with_one_decision_and_no_force(self):
        self.gate_4_ready()
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        phase = self.board()["phases"][4]
        self.assertEqual(phase["status"], "done")
        self.assertEqual(phase.get("forced"), "", "a ruled close is not an amber force")
        decisions = [ev for ev in self.events() if ev["event"] == "decision"]
        self.assertEqual(len(decisions), 1, decisions)
        self.assertEqual(decisions[0]["phase"], 4)
        self.assertIn(RULING, decisions[0]["note"])
        done = [ev for ev in self.events() if ev["event"] == "done" and ev["phase"] == 4]
        self.assertEqual(len(done), 1)
        self.assertNotIn("forced", done[0])
        self.assertEqual([ev for ev in self.events() if ev["event"] == "check"], [])
        self.assertNoWaitingWords(out.stdout, out.stderr)

    def test_ruled_with_another_problem_is_refused_naming_it(self):
        self.gate_4_ready(ticked=False)
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("step 2 is still to do", out.stderr)
        self.assertNotIn("NOT CONFIRMED verdict is present", out.stderr)
        self.assertStillRunning()
        self.assertEqual([ev for ev in self.events() if ev["event"] == "decision"], [])
        self.assertNoWaitingWords(out.stderr)

    def test_ruled_outside_a_desk_started_run_is_refused_pointing_at_force(self):
        self.gate_4_ready()
        out = self.close("--ruled", RULING, env={})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("--force", out.stderr)
        self.assertIn("started from the desk", out.stderr)
        self.assertStillRunning()
        self.assertEqual([ev for ev in self.events() if ev["event"] == "decision"], [])

    def test_ruled_with_no_verdict_to_rule_on_is_refused(self):
        self.gate_4_ready(verdict="CONFIRMED")
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("nothing to rule on", out.stderr)
        self.assertStillRunning()

    def test_ruled_on_another_phase_is_refused(self):
        self.gate_4_ready()
        out = self.run_pipeline("phase", "scratch", "5", "done", "--ruled", RULING, env=MACHINE)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Gate 4", out.stderr)

    def test_ruled_with_force_or_blank_is_refused(self):
        self.gate_4_ready()
        for extra in (("--ruled", RULING, "--force", "both"), ("--ruled", "  ")):
            with self.subTest(extra=extra):
                out = self.close(*extra)
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertStillRunning()

    # ---- the refusal's words

    def test_without_a_ruling_the_desk_run_is_told_what_to_do(self):
        self.gate_4_ready()
        out = self.close()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("rule on it with --ruled, or hold for a person", out.stderr)
        checks = [ev for ev in self.events() if ev["event"] == "check"]
        self.assertEqual(len(checks), 1)
        self.assertIn("rule on it with --ruled, or hold for a person", checks[0]["note"])
        self.assertNoWaitingWords(out.stderr)

    def test_a_run_not_started_from_the_desk_is_unchanged(self):
        self.gate_4_ready()
        out = self.close(env={})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn('a NOT CONFIRMED verdict is present: escalate, then close with --force "<the user\'s decision>"',
                      out.stderr)
        self.assertIn("a verdict is NOT CONFIRMED, and waits on your decision", self.events_text())
        self.assertNotIn("--ruled", out.stderr)

    # ---- crossing: none of these closes Gate 4

    def assert_not_closed_after(self, *log):
        self.gate_4_ready()
        self.ok("log", "scratch", *log, env=MACHINE)
        out = self.close()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("NOT CONFIRMED", out.stderr)
        self.assertStillRunning()

    def test_an_unrelated_decision_in_phase_4_does_not_close_it(self):
        self.assert_not_closed_after("We keep the old layout.", "--kind", "decision", "--phase", "4")

    def test_a_decision_naming_the_verdict_in_phase_4_does_not_close_it(self):
        self.assert_not_closed_after(f"Ruled on the NOT CONFIRMED verdict: {RULING}", "--kind", "decision",
                                     "--phase", "4")

    def test_an_escalation_alone_does_not_close_it(self):
        self.assert_not_closed_after("Claim 3 is NOT CONFIRMED.", "--kind", "escalated", "--phase", "4")

    def test_a_decision_logged_in_phase_5_does_not_close_it(self):
        self.assert_not_closed_after(RULING, "--kind", "decision", "--phase", "5")

    def test_a_ruled_pass_does_not_carry_into_the_next(self):
        """A ruling closes the pass it was given in; Gate 4 restarted with the
        verdict still there asks again."""
        self.gate_4_ready()
        self.assertEqual(self.close("--ruled", RULING).returncode, 0)
        self.ok("phase", "scratch", "4", "start", env=MACHINE)
        self.tick_steps(4)
        out = self.close()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("NOT CONFIRMED", out.stderr)

    # ---- hold 4

    def hold_4(self, env, answer=None):
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **env), n="4")
            if answer is None:
                code, out, err = self.bounded(proc, desk)
            else:
                self.reads_back(desk)
                desk.answer("GET", "/api/asks", 200, answer)
                code, out, err = self.finish(proc)
        return desk, code, out, err

    def test_hold_4_asks_naming_the_verdict_and_approve_closes_it_as_the_decision(self):
        self.gate_4_ready()
        desk, code, out, err = self.hold_4(MACHINE, answer=self.answered("approve", "Approve"))
        self.assertEqual(code, 0, out + err)
        asked = [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]
        self.assertEqual(len(asked), 1)
        self.assertIn("NOT CONFIRMED", asked[0]["question"])
        self.assertIn(CLAIM, asked[0]["question"])
        self.assertLessEqual(len(asked[0]["question"]), pipeline_module().ASK_QUESTION_MAX)
        phase = self.board()["phases"][4]
        self.assertEqual(phase["status"], "done")
        self.assertFalse(phase.get("forced"))
        decisions = [ev for ev in self.events() if ev["event"] == "decision" and ev["phase"] == 4]
        self.assertEqual(len(decisions), 1, decisions)
        self.assertIn("Approve", decisions[0]["note"])
        self.assertEqual([ev for ev in self.events() if ev["event"] == "check"], [])
        self.assertNoWaitingWords(out, err)

    def test_hold_4_with_another_problem_still_refuses_before_it_asks(self):
        self.gate_4_ready(ticked=False)
        desk, code, out, err = self.hold_4(MACHINE)
        self.assertEqual((code, self.of(desk, "POST", "/api/asks")), (2, []), out + err)
        self.assertIn("step 2 is still to do", err)

    def test_hold_4_outside_a_desk_started_run_still_refuses_the_verdict(self):
        self.gate_4_ready()
        desk, code, out, err = self.hold_4({})
        self.assertEqual((code, self.of(desk, "POST", "/api/asks")), (2, []), out + err)
        self.assertIn("phase 4 cannot close: a NOT CONFIRMED verdict is present", err)


# ---------------------------------------------------------------- criterion 10

class PhaseCommitCase(Wave3Case):
    def test_a_phase_event_in_a_desk_started_run_commits_the_board_before_its_push(self):
        self.on_a_branch()
        self.init_here()
        head = self.git("rev-parse", "HEAD")
        self.ok("phase", "scratch", "0", "start", env=MACHINE)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): phase 0 start")
        self.assertEqual(set(self.git("show", "--name-only", "--format=", "HEAD").split()), BOARD_FILES)
        self.assertEqual(self.origin_refs(self.origin)[f"refs/heads/{BRANCH}"], self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("status", "--porcelain", "--", "docs/boards"), "")

    def test_the_control_a_run_not_started_from_the_desk_commits_nothing(self):
        self.on_a_branch()
        self.init_here()
        head = self.git("rev-parse", "HEAD")
        self.ok("phase", "scratch", "0", "start")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)


class TickCase(Wave3Case):
    """The watcher runs `tick` with no --root, so these runs live under the
    default root, docs/superpowers, as a real run's do."""
    LEDGER = "docs/superpowers/boards/2026-09-13-scratch.json"
    BOARD_FILES = {LEDGER, "docs/superpowers/boards/2026-09-13-scratch.html",
                   "docs/superpowers/boards/2026-09-13-scratch.events.jsonl"}

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp.name, "docs", "superpowers")

    def live_run(self, phase=5):
        """A desk-started run in `phase`, its board committed an hour before
        and pushed, on a feature branch with a bare origin."""
        self.on_a_branch()
        self.init_here()
        self.ok("phase", "scratch", str(phase), "start")
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "board")
        self.backdate()
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")

    def backdate(self):
        """HEAD's commit rewritten with an hour-old committer date."""
        env = dict(os.environ, GIT_COMMITTER_DATE=OLD, GIT_AUTHOR_DATE=OLD, GIT_AUTHOR_NAME="Scratch",
                   GIT_AUTHOR_EMAIL="scratch@example.invalid", GIT_COMMITTER_NAME="Scratch",
                   GIT_COMMITTER_EMAIL="scratch@example.invalid")
        out = subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-q", "--amend", "--no-edit"],
                             cwd=self.tmp.name, capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def tick(self, env=MACHINE, cwd=None):
        environment = dict(os.environ)
        for name in (URL_VARIABLE, TOKEN_VARIABLE, WORK_ITEM_VARIABLE, "CLAUDE_CODE_SESSION_ID",
                     "ALYDASH_CREDENTIALS", "PIPELINE_TICK_MINUTES") + PROXY_VARIABLES + RUN_VARIABLES:
            environment.pop(name, None)
        environment.update(env)
        # No --root: the watcher runs `pipeline.py tick` in the session's cwd.
        return subprocess.run([sys.executable, PIPELINE, "tick"], capture_output=True, text=True,
                              cwd=cwd or self.tmp.name, env=environment)

    def origin_head(self):
        return self.origin_refs(self.origin)[f"refs/heads/{BRANCH}"]

    def assertSkipped(self, out, words, env=MACHINE):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        lines = out.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, out.stderr)
        self.assertIn("tick skipped", lines[0])
        self.assertIn(words, lines[0])

    def test_a_tick_with_no_ledger_writes_puts_a_new_commit_on_origin(self):
        self.live_run()
        before, events = self.git("rev-parse", "HEAD"), self.events_text()
        out = self.tick()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        head = self.git("rev-parse", "HEAD")
        self.assertNotEqual(head, before)
        self.assertEqual(self.git("rev-parse", "HEAD~1"), before)
        self.assertEqual(self.origin_head(), head)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "", "nothing changed: an empty commit")
        self.assertIn("phase 5", self.git("log", "-1", "--format=%s"))
        self.assertEqual(self.events_text(), events, "a tick writes no event")

    def test_a_second_tick_inside_the_threshold_does_nothing(self):
        self.live_run()
        self.assertEqual(self.tick().returncode, 0)
        head = self.git("rev-parse", "HEAD")
        out = self.tick()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.origin_head(), head)

    def test_the_threshold_is_pipeline_tick_minutes(self):
        self.live_run()
        self.assertEqual(self.tick().returncode, 0)
        head = self.git("rev-parse", "HEAD")
        out = self.tick(env=dict(MACHINE, PIPELINE_TICK_MINUTES="0"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))

    def aged(self, minutes):
        """The run's board committed `minutes` ago and pushed, as origin's newest commit."""
        self.ok("note", "scratch", "5", "--plain", f"Board {minutes} minutes old.")
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "board")
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - minutes * 60))
        env = dict(os.environ, GIT_COMMITTER_DATE=stamp, GIT_AUTHOR_DATE=stamp, GIT_AUTHOR_NAME="Scratch",
                   GIT_AUTHOR_EMAIL="scratch@example.invalid", GIT_COMMITTER_NAME="Scratch",
                   GIT_COMMITTER_EMAIL="scratch@example.invalid")
        out = subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-q", "--amend", "--no-edit"],
                             cwd=self.tmp.name, capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        # Gate 6 of wave 3 (lead's ruling): due is origin's age, so it is pushed.
        self.git("push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
        return self.git("rev-parse", "HEAD")

    def test_the_threshold_is_8_minutes(self):
        """Lead ruling on S7's correction 9: 8 minutes, so with the watcher
        asking every 1-minute pulse the worst gap is about 9 plus the push."""
        self.assertEqual(pipeline_module().TICK_MINUTES, 8)
        self.live_run()
        head = self.aged(7.5)
        self.assertEqual(self.tick().returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), head, "7.5 minutes old was ticked")
        head = self.aged(8.5)
        out = self.tick()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), head, "8.5 minutes old was not ticked")
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))

    def test_a_fresh_ledger_commit_is_not_ticked(self):
        self.live_run()
        self.ok("note", "scratch", "5", "--plain", "Slices handed out.")
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "fresh board")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.tick().returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.origin_head(), head)

    def test_changed_board_files_are_committed_alone(self):
        self.live_run()
        self.ok("note", "scratch", "5", "--plain", "Slices handed out.")
        with open(os.path.join(self.tmp.name, "other.txt"), "w") as f:
            f.write("not the board\n")
        self.git("add", "other.txt")
        out = self.tick()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(set(self.git("show", "--name-only", "--format=", "HEAD").split()) - self.BOARD_FILES, set())
        self.assertIn(self.LEDGER, self.git("show", "--name-only", "--format=", "HEAD").split())
        self.assertIn("A  other.txt", self.git("status", "--porcelain").splitlines())
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))

    def test_an_empty_tick_keeps_what_is_staged_staged(self):
        self.live_run()
        with open(os.path.join(self.tmp.name, "other.txt"), "w") as f:
            f.write("not the board\n")
        self.git("add", "other.txt")
        self.assertEqual(self.tick().returncode, 0)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "")
        self.assertIn("A  other.txt", self.git("status", "--porcelain").splitlines())

    def test_a_tick_from_a_folder_inside_the_checkout_finds_the_run(self):
        self.live_run()
        sub = os.path.join(self.tmp.name, "docs")
        before = self.git("rev-parse", "HEAD")
        self.assertEqual(self.tick(cwd=sub).returncode, 0)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), before)

    # ---- skips: one stderr line, exit 0, nothing committed

    def assertNothingMoved(self, head):
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.origin_head(), head)

    def test_skips_when_not_started_from_the_desk(self):
        self.live_run()
        head = self.git("rev-parse", "HEAD")
        self.assertSkipped(self.tick(env={}), "not started from the desk")
        self.assertNothingMoved(head)

    def conflict(self, kind):
        """A real merge, rebase or cherry-pick stopped on a conflict."""
        self.git("checkout", "-q", "-b", "other", "HEAD~1")
        with open(os.path.join(self.tmp.name, "clash.txt"), "w") as f:
            f.write("theirs\n")
        self.git("add", "clash.txt")
        self.git("commit", "-q", "-m", "theirs")
        self.git("checkout", "-q", BRANCH)
        with open(os.path.join(self.tmp.name, "clash.txt"), "w") as f:
            f.write("ours\n")
        self.git("add", "clash.txt")
        self.git("commit", "-q", "-m", "ours")
        self.backdate()
        self.git("push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
        head = self.git("rev-parse", "HEAD")
        args = {"merge": ["merge", "other"], "rebase": ["rebase", "other"], "cherry-pick": ["cherry-pick", "other"]}[kind]
        env = dict(os.environ, GIT_AUTHOR_NAME="Scratch", GIT_AUTHOR_EMAIL="scratch@example.invalid",
                   GIT_COMMITTER_NAME="Scratch", GIT_COMMITTER_EMAIL="scratch@example.invalid", GIT_EDITOR="true")
        out = subprocess.run(["git", "-c", "commit.gpgsign=false"] + args, cwd=self.tmp.name, capture_output=True,
                             text=True, env=env)
        self.assertNotEqual(out.returncode, 0, f"git {kind} did not stop on the conflict")
        return head

    def test_skips_during_a_merge_a_rebase_or_a_cherry_pick(self):
        for kind in ("merge", "rebase", "cherry-pick"):
            with self.subTest(kind=kind):
                self.setUp()
                self.live_run()
                head = self.conflict(kind)
                self.assertSkipped(self.tick(), f"{kind} is in progress")
                if kind != "rebase":
                    self.assertNothingMoved(head)
                self.assertEqual(self.origin_head(), head)

    def test_skips_while_the_index_is_locked(self):
        self.live_run()
        head = self.git("rev-parse", "HEAD")
        lock = os.path.join(self.tmp.name, self.git("rev-parse", "--git-path", "index.lock"))
        open(lock, "w").close()
        self.addCleanup(lambda: os.path.exists(lock) and os.remove(lock))
        self.assertSkipped(self.tick(), "index.lock")
        self.assertNothingMoved(head)

    def test_skips_with_no_live_run(self):
        cases = {
            "ended": lambda run: run["phases"][9].update(status="done"),
            "another branch's": lambda run: run.update(branch="feature/someone-else"),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                self.live_run()
                run = self.board()
                change(run)
                self.save_board(run)
                head = self.git("rev-parse", "HEAD")
                self.assertSkipped(self.tick(), "no live run")
                self.assertNothingMoved(head)

    def test_skips_at_phase_9(self):
        self.live_run(phase=9)
        head = self.git("rev-parse", "HEAD")
        self.assertSkipped(self.tick(), "Phase 9")
        self.assertNothingMoved(head)

    def test_skips_on_a_branch_the_pipeline_never_pushes(self):
        self.live_run()
        self.git("checkout", "-q", "main")
        self.git("checkout", "-q", BRANCH, "--", "docs")
        self.git("commit", "-q", "-m", "boards on main")
        run = self.board()
        run["branch"] = "main"
        self.save_board(run)
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "board says main")
        self.backdate()
        head = self.git("rev-parse", "HEAD")
        self.assertSkipped(self.tick(), "never pushes")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    # ---- the review record and the tick's commits

    def board_only_since(self, commit):
        p = pipeline_module()
        here = os.getcwd()
        os.chdir(self.tmp.name)
        try:
            return p.board_only_since(self.board(), commit)
        finally:
            os.chdir(here)

    def test_board_only_since_accepts_an_empty_tick_and_not_a_plain_empty_commit(self):
        self.live_run()
        reviewed = self.git("rev-parse", "HEAD")
        self.assertEqual(self.tick().returncode, 0)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "")
        self.assertTrue(self.board_only_since(reviewed), "an empty tick made the review stale")
        self.git("commit", "-q", "--allow-empty", "-m", "the fix pass")
        self.assertFalse(self.board_only_since(reviewed), "a plain empty commit was taken for a tick")

    def test_board_only_since_does_not_take_another_run_s_tick(self):
        self.live_run()
        reviewed = self.git("rev-parse", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "chore(other): ledger at phase 5\n\nPipeline-Tick: other")
        self.assertFalse(self.board_only_since(reviewed))


if __name__ == "__main__":
    unittest.main()
