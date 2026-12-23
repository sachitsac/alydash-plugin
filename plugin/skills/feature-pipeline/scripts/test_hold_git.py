#!/usr/bin/env python3
"""ALYDAS-1029, S1 (criterion 4). A hold, an answered hold, a pause and a
resume each reach the branch on origin as a commit of the run's own board
files, so git alone tells working, held and paused apart.

Every case runs `pipeline.py` as a real process in a scratch repository whose
origin is a bare repository under the case's own temp directory, against the
stub desk of `test_heartbeat`. Nothing here can reach a real remote.

  python3 -m unittest test_hold_git -v

Python 3.9+, stdlib only.
"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_heartbeat import HoldHelpers, Listener, ScratchRunCase  # noqa: E402

BRANCH = "feature/alydas-135-s6"
LEDGER = "docs/boards/2026-09-13-scratch.json"
BOARD_FILES = {"docs/boards/2026-09-13-scratch.json", "docs/boards/2026-09-13-scratch.html",
               "docs/boards/2026-09-13-scratch.events.jsonl"}


class HoldGitCase(HoldHelpers, ScratchRunCase):
    def origin_ledger(self, branch=BRANCH):
        """The ledger as origin's branch head has it, or None when it has none."""
        out = subprocess.run(["git", "-C", self.origin, "show", f"{branch}:{LEDGER}"],
                             capture_output=True, text=True)
        return json.loads(out.stdout) if out.returncode == 0 else None

    def head_files(self):
        """The files HEAD's commit changed."""
        return set(self.git("show", "--name-only", "--format=", "HEAD").split())

    def test_the_ledger_on_origin_holds_the_ask_and_its_question_before_the_wait(self):
        self.phase_2_ready()
        seen = []

        def first_poll(path):
            # Inside the stub's first read of the answer: the wait has begun.
            if not seen:
                seen.append(self.origin_ledger())
            return {"ask": dict(self.ASK)}

        with Listener(routes={("POST", "/api/asks"): (201, {"ask": dict(self.ASK)}),
                              ("GET", "/api/asks"): (200, first_poll)}) as desk:
            proc = self.start_hold(self.desk_env(desk), "--question", "Pick a layout?")
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        held = seen[0]["phases"][2]
        self.assertEqual(held["status"], "blocked")
        self.assertEqual(held["hold"]["ask"], "ask-1")
        self.assertEqual(held["hold"]["question"], "Pick a layout?")
        self.assertEqual(held["hold"]["fingerprint"], "hold:2:1")
        # Answered: the close is committed and pushed too, so origin no longer says held.
        after = self.origin_ledger()["phases"][2]
        self.assertEqual(after["status"], "done")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): phase 2 answered on the desk")

    def test_the_hold_commits_only_the_run_s_board_files(self):
        """A file staged for something else is neither committed nor unstaged."""
        self.phase_2_ready()
        with open(os.path.join(self.tmp.name, "other.txt"), "w") as f:
            f.write("not the board\n")
        self.git("add", "other.txt")
        with self.asking_desk() as desk:
            proc = self.start_hold(self.desk_env(desk))
            self.reads_back(desk)
            subjects = self.git("log", "--format=%s", "-3").splitlines()
            self.assertIn("chore(scratch): hold at phase 2", subjects)
            held = self.git("log", "--format=%H", "--grep", "hold at phase 2", "-1")
            files = set(self.git("show", "--name-only", "--format=", held).split())
            proc.kill()
            proc.communicate()
        self.assertEqual(files, BOARD_FILES)
        self.assertIn("A  other.txt", self.git("status", "--porcelain").splitlines())

    def test_with_the_desk_unreachable_origin_still_holds_the_hold_with_no_ask(self):
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("POST", "/api/asks", 500, {"error": "down"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk), "--question", "Pick a layout?"))
        self.assertEqual(code, 4, out + err)
        held = self.origin_ledger()["phases"][2]
        self.assertEqual(held["status"], "blocked")
        self.assertIsNone(held["hold"]["ask"])
        self.assertEqual(held["hold"]["question"], "Pick a layout?")

    def test_the_control_a_working_phase_on_origin_has_no_hold(self):
        """What separates held from working: the same run, committed and pushed
        while Phase 2 runs, carries no hold."""
        self.phase_2_ready()
        self.git("add", "docs/boards")
        self.git("commit", "-q", "-m", "board")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        working = self.origin_ledger()["phases"][2]
        self.assertEqual(working["status"], "active")
        self.assertNotIn("hold", working)

    def test_nothing_is_committed_on_a_branch_the_pipeline_never_pushes(self):
        self.origin = self.repo_with_origin()
        self.phase_2_ready()
        self.assertEqual(self.git("branch", "--show-current"), "main")
        head = self.git("rev-parse", "HEAD")
        with self.asking_desk() as desk:
            # Forced past the desk-can-open check: main is never pushed, so the page is not on origin.
            proc = self.start_hold(self.desk_env(desk), "--force", "a scratch run on main")
            self.reads_back(desk)
            moved = self.git("rev-parse", "HEAD")
            proc.kill()
            proc.communicate()
        self.assertEqual(moved, head, "the hold committed on main")

    def test_a_resumed_hold_keeps_the_question_the_person_was_asked(self):
        """The runner resumes a hold with no --question (runner.mjs: `hold <slug> <n>`).
        Nothing is asked again, so the question on the ledger stays the one
        the person saw, and nothing new is committed."""
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("GET", "/api/asks", 401, {"error": "no"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk), "--question", "Pick a layout?"))
        self.assertEqual(code, 5, out + err)
        head = self.git("rev-parse", "HEAD")
        with self.asking_desk() as desk:
            desk.answer("GET", "/api/asks", 401, {"error": "no"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk)))
        self.assertEqual(code, 5, out + err)
        self.assertEqual(self.board()["phases"][2]["hold"]["question"], "Pick a layout?")
        self.assertEqual(self.git("rev-parse", "HEAD"), head, "a resume with nothing new committed again")

    # ---------- Gate 6 fix: a push that fails is not waited past ----------

    NOT_PUSHED = 7  # pipeline.NOT_PUSHED_EXIT, written out so the red is the behaviour, not a missing name

    def refuse(self, holds_only):
        """Origin refuses, through a pre-receive hook on the bare repository,
        every push (`holds_only` False) or only a push whose new head is a
        hold's commit. Each refused push adds a line to `refused.txt` beside it."""
        self.refusals = os.path.join(os.path.dirname(self.origin), "refused.txt")
        hook = os.path.join(self.origin, "hooks", "pre-receive")
        test = 'git log -1 --format=%s "$new" | grep -q "hold at phase"' if holds_only else "true"
        with open(hook, "w") as f:
            f.write("#!/bin/sh\nwhile read old new ref; do\n"
                    f"  if {test}; then echo refused >> '{self.refusals}';"
                    " echo 'scratch origin: refused' >&2; exit 1; fi\ndone\n")
        os.chmod(hook, 0o755)

    def refused_count(self):
        if not os.path.exists(self.refusals):
            return 0
        with open(self.refusals) as f:
            return len(f.read().splitlines())

    def wrong_events(self):
        return [json.loads(line) for line in self.events_text().splitlines()
                if line.strip() and json.loads(line).get("event") == "wrong"]

    def test_a_hold_whose_push_fails_does_not_wait(self):
        """The hold's commit is refused twice (one retry): hold says so on
        stderr and on the run log, reads nothing back (the wait never began)
        and exits NOT_PUSHED, the hold kept on the local ledger and commit."""
        self.phase_2_ready()
        self.refuse(holds_only=True)
        with self.asking_desk() as desk:
            code, out, err = self.bounded(self.start_hold(self.desk_env(desk), "--question", "Pick a layout?"), desk)
        self.assertEqual(code, self.NOT_PUSHED, out + err)
        self.assertEqual(self.of(desk, "GET", "/api/asks"), [], "hold waited on a hold origin does not have")
        self.assertEqual(self.refused_count(), 2, "the hold's push is tried twice")
        self.assertIn("was not pushed", err)
        self.assertIn("scratch origin: refused", err)
        self.assertNotIn("waiting on the desk", out)
        wrong = [e for e in self.wrong_events() if e.get("phase") == 2]
        self.assertEqual(len(wrong), 1, wrong)
        self.assertIn("not pushed", wrong[0]["note"])
        self.assertIn("scratch origin: refused", wrong[0]["note"])
        on_origin = self.origin_ledger()
        self.assertTrue(on_origin is None or "hold" not in on_origin["phases"][2], "origin shows the hold")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): hold at phase 2")
        self.assertEqual(self.board()["phases"][2]["hold"]["ask"], "ask-1")

    def test_a_hold_held_again_after_its_push_failed_pushes_before_it_waits(self):
        """The fix is to hold again: the recorded Ask is read back, nothing new
        is raised, and origin has the hold before the first read."""
        self.phase_2_ready()
        self.refuse(holds_only=True)
        with self.asking_desk() as desk:
            code, out, err = self.bounded(self.start_hold(self.desk_env(desk), "--question", "Pick a layout?"), desk)
        self.assertEqual(code, self.NOT_PUSHED, out + err)
        os.remove(os.path.join(self.origin, "hooks", "pre-receive"))
        seen = []

        def first_poll(path):
            if not seen:
                seen.append(self.origin_ledger())
            return {"ask": dict(self.ASK)}

        with Listener(routes={("POST", "/api/asks"): (201, {"ask": dict(self.ASK)}),
                              ("GET", "/api/asks"): (200, first_poll)}) as desk:
            proc = self.start_hold(self.desk_env(desk))
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
            self.assertEqual(self.of(desk, "POST", "/api/asks"), [], "a second Ask was raised")
        self.assertEqual(code, 0, out + err)
        held = seen[0]["phases"][2]
        self.assertEqual(held["hold"]["ask"], "ask-1")
        self.assertEqual(held["hold"]["question"], "Pick a layout?")

    def test_a_hold_whose_branch_cannot_push_raises_nothing(self):
        """Gate 4 recording no file, so no file check: a branch origin refuses
        is found before the Ask is raised, and nothing is asked on the desk."""
        self.origin = self.repo_with_origin()
        self.on_a_feature_branch(self.origin)
        self.init_scratch("--hold", "4")
        os.makedirs(os.path.join(self.root, "plans"), exist_ok=True)
        with open(os.path.join(self.root, "plans", "2026-09-13-scratch.md"), "w", encoding="utf-8") as f:
            f.write("# Plan\n\n## Brief verification\n\n| # | Claim | Verdict |\n|---|---|---|\n| 1 | a claim | CONFIRMED |\n")
        for args in (("phase", "scratch", "4", "start"), ("note", "scratch", "4", "--plain", self.PLAIN)):
            out = self.run_pipeline(*args)
            self.assertEqual(out.returncode, 0, out.stderr)
        self.tick_steps(4)
        self.refuse(holds_only=False)
        with self.asking_desk() as desk:
            code, out, err = self.bounded(self.start_hold(self.desk_env(desk), n="4"), desk)
        self.assertEqual(code, self.NOT_PUSHED, out + err)
        self.assertEqual(self.of(desk, "POST", "/api/asks"), [], "an Ask was raised")
        self.assertIn("was not pushed", err)
        self.assertEqual(len([e for e in self.wrong_events() if e.get("phase") == 4]), 1)

    def test_a_forced_hold_whose_push_fails_waits_and_says_so(self):
        """`--force` is the person's ruling to hold anyway: it goes past a
        refused hold push too, said on stderr and on the run log."""
        self.phase_2_ready()
        self.refuse(holds_only=True)
        with self.asking_desk() as desk:
            proc = self.start_hold(self.desk_env(desk), "--force", "Sachit ruled: hold on the local page")
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertIn("was not pushed", err)
        self.assertEqual(len([e for e in self.wrong_events() if e.get("phase") == 2]), 1)

    # ---------- log --kind paused|resumed --commit (I7) ----------

    def test_a_pause_and_a_resume_are_committed_and_pushed(self):
        self.phase_2_ready()
        for kind, words in (("paused", "machine paused"), ("resumed", "machine resumed")):
            with self.subTest(kind=kind):
                out = self.run_pipeline("log", "scratch", words, "--kind", kind, "--commit")
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(self.git("log", "-1", "--format=%s"), f"chore(scratch): {words}")
                self.assertLessEqual(self.head_files(), BOARD_FILES)
                self.assertIn(LEDGER, self.head_files())
                ledger = self.origin_ledger()
                self.assertIsNotNone(ledger, "the pause was not pushed")
                events = self.git("show", f"HEAD:docs/boards/2026-09-13-scratch.events.jsonl").splitlines()
                self.assertEqual(json.loads(events[-1])["event"], kind)

    def test_a_log_line_without_commit_commits_nothing(self):
        self.phase_2_ready()
        head = self.git("rev-parse", "HEAD")
        out = self.run_pipeline("log", "scratch", "machine paused", "--kind", "paused")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_a_commit_that_fails_exits_2_and_says_why(self):
        self.phase_2_ready()
        hook = os.path.join(self.tmp.name, ".git", "hooks", "pre-commit")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\necho 'scratch hook: refused' >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        out = self.run_pipeline("log", "scratch", "machine paused", "--kind", "paused", "--commit")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("not committed", out.stderr)
        self.assertIn("scratch hook: refused", out.stderr)

    def test_a_push_that_fails_exits_not_pushed_with_one_line(self):
        """Gate 6 fix. The line is committed, the push refused (and retried
        once): one stderr line names it, and the exit is NOT_PUSHED."""
        self.phase_2_ready()
        self.refuse(holds_only=False)
        out = self.run_pipeline("log", "scratch", "machine paused", "--kind", "paused", "--commit")
        self.assertEqual(out.returncode, self.NOT_PUSHED, out.stdout + out.stderr)
        lines = [line for line in out.stderr.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, out.stderr)
        self.assertIn("was not pushed", lines[0])
        self.assertIn("scratch origin: refused", lines[0])
        self.assertEqual(self.refused_count(), 2, "the push is tried twice")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): machine paused")


if __name__ == "__main__":
    unittest.main()
