#!/usr/bin/env python3
"""ALYDAS-1029, Gate 6 of wave 3: the guards S7's tests did not hold.

Each case here was written against a mutant of pipeline.py that every case in
test_wave3_1029 let through (the residuals doc for wave 3 names each), and is
red against that mutant and green on the real code. They borrow
test_wave3_1029's helpers without inheriting its cases, so those do not run
twice.

Every case runs `pipeline.py` as a real process in a scratch repository whose
origin is a bare repository under the case's own temp directory. Nothing here
can reach a real remote.

  python3 -m unittest test_gate6w3_1029 -v

Python 3.9+, stdlib only.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_wave3_1029 as w3  # noqa: E402
from test_heartbeat import pipeline_module  # noqa: E402

MACHINE, RULING, CLAIM, BRANCH = w3.MACHINE, w3.RULING, w3.CLAIM, w3.BRANCH


class RulingCase(w3.Wave3Case):
    """Criterion 9 crossed with the hold, the event, and origin."""
    PLAN = w3.RuledCase.PLAN
    plan = w3.RuledCase.plan
    gate_4_ready = w3.RuledCase.gate_4_ready
    close = w3.RuledCase.close
    assertStillRunning = w3.RuledCase.assertStillRunning

    def decisions(self):
        return [ev for ev in self.events() if ev["event"] == "decision"]

    def test_ruled_does_not_pass_a_gate_4_that_waits_for_a_persons_review(self):
        """Gate 4 in the run's holds: the person asked to review it, so the
        run's own ruling does not close it, and nothing is logged as decided."""
        self.on_a_branch()
        self.init_here("--hold", "4")
        self.assertEqual(pipeline_module().run_holds(self.board()), [4])
        self.plan("NOT CONFIRMED")
        self.ok("phase", "scratch", "4", "start")
        self.ok("note", "scratch", "4", "--plain", "Nine claims held; claim 3 did not.")
        self.tick_steps(4)
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("waits for your review", out.stderr)
        self.assertStillRunning()
        self.assertEqual(self.decisions(), [])

    def test_ruled_on_any_other_event_of_gate_4_is_refused(self):
        self.gate_4_ready()
        for extra in (("start",), ("skipped", "--note", "skipping it")):
            with self.subTest(extra=extra):
                out = self.run_pipeline("phase", "scratch", "4", *extra, "--ruled", RULING, env=MACHINE)
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertIn("no verdict to rule on", out.stderr)
                self.assertStillRunning()
                self.assertEqual(self.decisions(), [])

    def test_the_ruled_close_and_its_decision_are_on_origin(self):
        """The ruling is committed with the close and pushed, so origin's
        ledger shows Gate 4 done and its log carries the decision."""
        self.gate_4_ready()
        self.assertEqual(self.close("--ruled", RULING).returncode, 0)
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): phase 4 done")
        self.assertEqual(self.origin_refs(self.origin)[f"refs/heads/{BRANCH}"], head)
        ledger = json.loads(self.git("show", f"{head}:docs/boards/2026-09-13-scratch.json"))
        self.assertEqual(ledger["phases"][4]["status"], "done")
        events = [json.loads(line) for line in
                  self.git("show", f"{head}:docs/boards/2026-09-13-scratch.events.jsonl").splitlines() if line.strip()]
        self.assertEqual([ev["phase"] for ev in events if ev["event"] == "decision"], [4])
        self.assertIn(RULING, next(ev["note"] for ev in events if ev["event"] == "decision"))
        self.assertNotIn("waits on your decision", self.git("show", f"{head}:docs/boards/2026-09-13-scratch.html"))
        self.assertEqual(self.git("status", "--porcelain", "--", "docs/boards"), "")

    def test_a_desk_started_phase_event_on_main_commits_nothing(self):
        """The board commit at a phase event follows the push: on a branch the
        pipeline never pushes (main), nothing is committed either."""
        self.origin = self.repo_with_origin()
        self.init_here()
        head = self.git("rev-parse", "HEAD")
        self.ok("phase", "scratch", "0", "start", env=MACHINE)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.origin_refs(self.origin)["refs/heads/main"], head)

    def held_4(self, answer=None):
        """hold 4 in a desk-started run, until its Ask is raised (killed
        there, the Ask unanswered), or answered with `answer`."""
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **MACHINE), n="4")
            self.reads_back(desk)
            if answer is None:
                proc.kill()
                proc.communicate()
            else:
                desk.answer("GET", "/api/asks", 200, answer)
                code, out, err = self.finish(proc)
                self.assertEqual(code, 0, out + err)
        return desk

    def test_ruled_waits_for_a_hold_whose_ask_has_no_answer(self):
        """Lead's ruling on probe I: a run that asked a person does not rule
        over the question while it is open; it waits with hold."""
        self.gate_4_ready()
        self.held_4()
        self.assertEqual(self.board()["phases"][4]["status"], "blocked")
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("hold scratch 4", out.stderr)
        self.assertIn("no answer yet", out.stderr)
        self.assertEqual(self.board()["phases"][4]["status"], "blocked")
        self.assertEqual(self.decisions(), [])

    def test_a_hold_answered_send_back_does_not_block_a_ruling_on_the_next_pass(self):
        self.gate_4_ready()
        self.held_4(self.answered("send-back", "Send back", note="Look at claim 3 again."))
        phase = self.board()["phases"][4]
        self.assertEqual(phase["status"], "active")
        self.assertFalse((phase.get("hold") or {}).get("ask"))
        self.ok("note", "scratch", "4", "--plain", "Claim 3 still did not hold.")
        self.tick_steps(4)
        out = self.close("--ruled", RULING)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.board()["phases"][4]["status"], "done")

    def test_a_long_question_still_names_the_verdict(self):
        """hold 4's own --question is cut, never the NOT CONFIRMED appendix."""
        self.gate_4_ready()
        question = "Gate 4 of the scratch run is ready, and here is a great deal more about it. " * 6
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **MACHINE), "--question", question, n="4")
            self.reads_back(desk)
            proc.kill()
            proc.communicate()
        asked = [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]
        self.assertEqual(len(asked), 1)
        self.assertLessEqual(len(asked[0]["question"]), pipeline_module().ASK_QUESTION_MAX)
        self.assertIn("NOT CONFIRMED", asked[0]["question"])
        self.assertIn(CLAIM, asked[0]["question"])


class TickingCase(w3.Wave3Case):
    """Criterion 10 crossed with the phase, the run, the slug, git's state and the push."""
    LEDGER, BOARD_FILES = w3.TickCase.LEDGER, w3.TickCase.BOARD_FILES
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp.name, "docs", "superpowers")

    live_run = w3.TickCase.live_run
    backdate = w3.TickCase.backdate
    tick = w3.TickCase.tick
    origin_head = w3.TickCase.origin_head
    assertSkipped = w3.TickCase.assertSkipped
    assertNothingMoved = w3.TickCase.assertNothingMoved
    board_only_since = w3.TickCase.board_only_since

    def boards(self, name=""):
        return os.path.join(self.root, "boards", name)

    def assertTicked(self, out, before, slug="scratch"):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))
        self.assertTrue(self.git("log", "-1", "--format=%s").startswith(f"chore({slug}): still at phase"))

    def test_a_tick_commit_carries_the_trailer_the_pre_push_skip_reads(self):
        """The desk's scripts/pre-push-skip.sh skips an empty commit only when
        git reads a `Pipeline-Tick` trailer on it; this pins the key, as git
        parses trailers, not as a line of text."""
        self.live_run()
        self.assertEqual(self.tick().returncode, 0)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "")
        self.assertEqual(self.git("log", "-1", "--format=%(trailers:key=Pipeline-Tick,valueonly)").strip(), "scratch")

    def test_a_run_in_phase_8_or_phase_0_still_ticks(self):
        """Only Phase 9 is skipped: a long review or frame is still a live run."""
        for phase in (8, 0):
            with self.subTest(phase=phase):
                self.setUp()
                self.live_run(phase=phase)
                before = self.git("rev-parse", "HEAD")
                self.assertTicked(self.tick(), before)

    def test_a_run_whose_phase_9_was_skipped_has_ended(self):
        self.live_run()
        run = self.board()
        run["phases"][9].update(status="skipped")
        self.save_board(run)
        head = self.git("rev-parse", "HEAD")
        self.assertSkipped(self.tick(), "no live run")
        self.assertNothingMoved(head)

    def test_with_two_live_runs_on_the_branch_the_newest_ticks(self):
        self.live_run()
        older = self.board()
        older["slug"], older["date"] = "older", "2026-09-12"
        with open(self.boards("2026-09-12-older.json"), "w", encoding="utf-8") as f:
            json.dump(older, f)
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "an older run on the branch")
        self.backdate()
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        before = self.git("rev-parse", "HEAD")
        self.assertTicked(self.tick(), before, slug="scratch")

    def test_a_ledger_that_cannot_be_read_beside_the_run_is_passed_over(self):
        self.live_run()
        with open(self.boards("2026-09-14-broken.json"), "w", encoding="utf-8") as f:
            f.write("{ not a ledger")
        before = self.git("rev-parse", "HEAD")
        self.assertTicked(self.tick(), before)

    def test_another_runs_tick_with_a_longer_slug_is_not_this_runs(self):
        """`scratch-2`'s tick is not `scratch`'s: it does not keep scratch's
        review fresh."""
        self.live_run()
        reviewed = self.git("rev-parse", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "chore(scratch-2): still at phase 5\n\nPipeline-Tick: scratch-2")
        self.assertFalse(self.board_only_since(reviewed), "scratch-2's tick kept scratch's review fresh")

    def test_a_code_commit_carrying_this_runs_trailer_makes_the_review_stale(self):
        """The trailer marks a tick only on a commit that changed nothing but
        the board: a code commit carrying `Pipeline-Tick: scratch` is code."""
        self.live_run()
        reviewed = self.git("rev-parse", "HEAD")
        with open(os.path.join(self.tmp.name, "src.txt"), "w") as f:
            f.write("code\n")
        self.git("add", "src.txt")
        self.git("commit", "-q", "-m", "chore(scratch): still at phase 5\n\nPipeline-Tick: scratch")
        self.assertFalse(self.board_only_since(reviewed), "a code commit with the trailer kept the review fresh")

    def stopped(self, kind):
        """A revert, or a `git am` (rebase-apply, the branch still checked
        out), stopped on a conflict."""
        env = dict(os.environ, GIT_AUTHOR_NAME="Scratch", GIT_AUTHOR_EMAIL="scratch@example.invalid",
                   GIT_COMMITTER_NAME="Scratch", GIT_COMMITTER_EMAIL="scratch@example.invalid", GIT_EDITOR="true")
        clash = os.path.join(self.tmp.name, "clash.txt")
        if kind == "revert":
            for text in ("first\n", "second\n"):
                with open(clash, "w") as f:
                    f.write(text)
                self.git("add", "clash.txt")
                self.git("commit", "-q", "-m", text.strip())
            args = ["revert", "HEAD~1"]
        else:
            self.git("checkout", "-q", "-b", "other", "HEAD~1")
            with open(clash, "w") as f:
                f.write("theirs\n")
            self.git("add", "clash.txt")
            self.git("commit", "-q", "-m", "theirs")
            patch = self.git("format-patch", "-1", "--stdout", "HEAD")
            self.git("checkout", "-q", BRANCH)
            with open(clash, "w") as f:
                f.write("ours\n")
            self.git("add", "clash.txt")
            self.git("commit", "-q", "-m", "ours")
            with open(os.path.join(self.tmp.name, "theirs.patch"), "w") as f:
                f.write(patch + "\n")
            args = ["am", "theirs.patch"]
        self.backdate()
        self.git("push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
        head = self.git("rev-parse", "HEAD")
        out = subprocess.run(["git", "-c", "commit.gpgsign=false"] + args, cwd=self.tmp.name, capture_output=True,
                             text=True, env=env)
        self.assertNotEqual(out.returncode, 0, f"git {kind} did not stop on the conflict")
        return head

    def test_skips_during_a_revert_or_a_git_am(self):
        for kind, marker, word in (("revert", "REVERT_HEAD", "revert"), ("am", "rebase-apply", "rebase")):
            with self.subTest(kind=kind):
                self.setUp()
                self.live_run()
                head = self.stopped(kind)
                self.assertEqual(self.git("branch", "--show-current"), BRANCH)
                self.assertTrue(os.path.exists(os.path.join(self.tmp.name, self.git("rev-parse", "--git-path", marker))))
                self.assertSkipped(self.tick(), f"{word} is in progress")
                self.assertEqual(self.origin_head(), head)

    def test_skips_while_a_linked_worktrees_index_is_locked(self):
        """Real runs live in linked worktrees, whose index.lock is under the
        main repository's .git/worktrees/<name>, not <checkout>/.git."""
        self.live_run()
        self.git("checkout", "-q", "main")
        tree = os.path.join(self.tmp.name, "linked")
        self.git("worktree", "add", "-q", tree, BRANCH)
        lock = self.git("rev-parse", "--path-format=absolute", "--git-path", "index.lock", cwd=tree)
        self.assertNotIn(os.path.join(tree, ".git"), lock)
        open(lock, "w").close()
        self.addCleanup(lambda: os.path.exists(lock) and os.remove(lock))
        head = self.git("rev-parse", "HEAD", cwd=tree)
        self.assertSkipped(self.tick(cwd=tree), "index.lock")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=tree), head)

    def origin_gone(self):
        gone = os.path.join(self.tmp.name, "gone.git")
        shutil.move(self.origin, gone)
        self.addCleanup(lambda: os.path.exists(gone) and shutil.move(gone, self.origin))
        return lambda: shutil.move(gone, self.origin)

    def test_a_failed_push_is_retried_at_the_next_tick_with_no_second_empty_commit(self):
        """Lead's ruling on probe C: due is judged by what origin has, so a
        tick whose push failed is pushed at the next one, at the default
        threshold, and nothing new is committed for it."""
        self.live_run()
        back = self.origin_gone()
        out = self.tick()
        self.assertEqual(out.returncode, pipeline_module().NOT_PUSHED_EXIT, out.stdout + out.stderr)
        ticked = self.git("rev-parse", "HEAD")
        back()
        out = self.tick()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), ticked, "a second commit was made for the retry")
        self.assertEqual(self.origin_head(), ticked)

    def test_two_failed_ticks_leave_one_empty_tick_commit(self):
        self.live_run()
        before = self.git("rev-parse", "HEAD")
        self.origin_gone()
        for _ in range(2):
            out = self.tick(env=dict(MACHINE, PIPELINE_TICK_MINUTES="0"))
            self.assertEqual(out.returncode, pipeline_module().NOT_PUSHED_EXIT, out.stdout + out.stderr)
        self.assertEqual(self.git("rev-list", "--count", f"{before}..HEAD"), "1")

    def test_a_push_that_fails_is_an_exit_7_and_the_commit_stays(self):
        self.live_run()
        pushed = self.origin_head()
        gone = os.path.join(self.tmp.name, "gone.git")
        shutil.move(self.origin, gone)
        self.addCleanup(lambda: os.path.exists(gone) and shutil.move(gone, self.origin))
        before = self.git("rev-parse", "HEAD")
        out = self.tick()
        self.assertEqual(out.returncode, pipeline_module().NOT_PUSHED_EXIT, out.stdout + out.stderr)
        self.assertIn("was not pushed", out.stderr)
        # Lead's ruling on probe F: the refusal says origin waits on the pre-push.
        self.assertIn("origin stays at its last commit until the branch's pre-push passes", out.stderr)
        self.assertNotIn("ticked", out.stdout)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), before)
        shutil.move(gone, self.origin)
        self.assertEqual(self.origin_head(), pushed)


if __name__ == "__main__":
    unittest.main()
