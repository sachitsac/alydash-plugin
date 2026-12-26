#!/usr/bin/env python3
"""ALYDAS-1029, Gate 8 (skill side): findings K-1, K-2, K-3 and K-5.

K-1. In a desk-started run, Gate 4's refusal over a NOT CONFIRMED verdict
offers --ruled or a hold, never --force (which says a person ruled). Outside
a desk-started run the old closing line stays word for word.

K-2. hold 4's question names the claim that failed, never a legend line that
lists the verdict words.

K-3. On a machine, `phase <slug> 7 done` applies the render rule `hold 7`
does: the screens' render is recorded, in the desk or saying what differs.

K-5. When origin's default branch is unknown, the advice printed is a command
that works, and when origin cannot be reached the message says so.

Every case runs `pipeline.py` as a real process in a scratch repository whose
origin is a bare repository under the case's own temp directory. Nothing here
can reach a real remote. They borrow test_wave3_1029's helpers without
inheriting its cases, so those do not run twice.

  python3 -m unittest test_gate8_1029 -v

Python 3.9+, stdlib only.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_wave3_1029 as w3  # noqa: E402
from test_heartbeat import pipeline_module  # noqa: E402

MACHINE, RULING, CLAIM, BRANCH = w3.MACHINE, w3.RULING, w3.CLAIM, w3.BRANCH
OLD_FORCE_LINE = 'fix them, or pass --force "reason" to close anyway (recorded on the board).'
LEGEND = "Each claim is ruled CONFIRMED / PARTIALLY CONFIRMED / NOT CONFIRMED / UNVERIFIABLE against the code."


class GateFourCase(w3.Wave3Case):
    """K-1 and K-2: Gate 4's words in a desk-started run."""
    PLAN = w3.RuledCase.PLAN
    plan = w3.RuledCase.plan
    gate_4_ready = w3.RuledCase.gate_4_ready
    close = w3.RuledCase.close
    assertStillRunning = w3.RuledCase.assertStillRunning

    # ---- K-1

    def test_a_desk_run_whose_only_problem_is_the_verdict_is_not_offered_force(self):
        self.gate_4_ready()
        out = self.close()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertNotIn("--force", out.stderr)
        self.assertIn("--ruled", out.stderr)
        self.assertIn("hold scratch 4", out.stderr)
        self.assertStillRunning()

    def test_a_desk_run_with_the_verdict_and_another_problem_is_not_offered_force(self):
        self.gate_4_ready(ticked=False)
        out = self.close()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("step 2 is still to do", out.stderr)
        self.assertNotIn("--force", out.stderr)
        self.assertIn("--ruled", out.stderr)
        self.assertStillRunning()

    def test_a_desk_run_refused_on_another_phase_keeps_the_force_line(self):
        """Control: K-1 is about the verdict; any other refusal is as before."""
        self.on_a_branch()
        self.init_here()
        self.ok("phase", "scratch", "5", "start", env=MACHINE)
        out = self.run_pipeline("phase", "scratch", "5", "done", env=MACHINE)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(OLD_FORCE_LINE, out.stderr)

    def test_outside_a_desk_run_the_old_line_stays_word_for_word(self):
        """Control: a person is there to rule with --force."""
        self.gate_4_ready()
        out = self.close(env={})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(OLD_FORCE_LINE, out.stderr)
        self.assertEqual(out.stderr.strip().splitlines()[-1], OLD_FORCE_LINE)

    # ---- K-2

    def write_plan(self, body):
        os.makedirs(os.path.join(self.root, "plans"), exist_ok=True)
        with open(os.path.join(self.root, self.PLAN), "w", encoding="utf-8") as f:
            f.write(body)

    def verdict(self):
        return pipeline_module().unconfirmed_verdict({"root": self.root, "slug": "scratch"})

    def test_the_question_skips_a_legend_that_comes_before_the_claim(self):
        self.write_plan("# Plan\n\n## Brief verification\n\n" + LEGEND + "\n\n"
                        "| # | Claim | Verdict |\n|---|---|---|\n| 1 | the board renders | CONFIRMED |\n"
                        f"| 3 | {CLAIM} | NOT CONFIRMED |\n")
        self.assertEqual(self.verdict(), f"3 {CLAIM}")

    def test_with_two_failed_claims_after_a_legend_the_first_is_named(self):
        self.write_plan("# Plan\n\n## Brief verification\n\n" + LEGEND + "\n\n"
                        "| # | Claim | Verdict |\n|---|---|---|\n"
                        f"| 3 | {CLAIM} | NOT CONFIRMED |\n| 4 | the tile shows the model | NOT CONFIRMED |\n")
        self.assertEqual(self.verdict(), f"3 {CLAIM}")

    def test_a_legend_wrapped_over_two_lines_is_skipped(self):
        """references/phases.md §4 wraps the vocabulary this way; copied into a plan."""
        self.write_plan("# Plan\n\n## Brief verification\n\n"
                        "Rule CONFIRMED / PARTIALLY CONFIRMED / NOT CONFIRMED /\n"
                        "UNVERIFIABLE; any NOT CONFIRMED stops the run.\n\n"
                        f"| 3 | {CLAIM} | NOT CONFIRMED |\n")
        self.assertEqual(self.verdict(), f"3 {CLAIM}")

    def test_a_plan_with_only_a_legend_names_no_claim(self):
        self.write_plan("# Plan\n\n## Brief verification\n\n" + LEGEND + "\n")
        self.assertEqual(self.verdict(), "")

    def test_without_a_legend_the_claim_is_named_as_before(self):
        """Control."""
        self.write_plan("# Plan\n\n## Brief verification\n\n"
                        f"| # | Claim | Verdict |\n|---|---|---|\n| 3 | {CLAIM} | NOT CONFIRMED (no retry yet) |\n")
        self.assertEqual(self.verdict(), f"3 {CLAIM} (no retry yet)")

    def test_hold_4_asks_naming_the_claim_not_the_legend(self):
        self.gate_4_ready()
        self.write_plan("# Plan\n\n## Brief verification\n\n" + LEGEND + "\n\n"
                        f"| # | Claim | Verdict |\n|---|---|---|\n| 3 | {CLAIM} | NOT CONFIRMED |\n")
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **MACHINE), n="4")
            self.reads_back(desk)
            proc.kill()
            proc.communicate()
        asked = [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]
        self.assertEqual(len(asked), 1)
        self.assertTrue(asked[0]["question"].endswith(f"NOT CONFIRMED: 3 {CLAIM}"), asked[0]["question"])
        self.assertNotIn("UNVERIFIABLE", asked[0]["question"])


class GateSevenCase(w3.Wave3Case):
    """K-3: on a machine, Gate 7's close needs the render record hold 7 needs."""
    EVIDENCE = ("# Evidence\n\n![The page](screenshots/page.png)\n"
                "Browser suite (pnpm e2e, final tree at abc1234): 160 passed, 0 failed\n")

    def gate_7_ready(self, env=MACHINE):
        self.on_a_branch()
        self.init_here()
        self.ok("phase", "scratch", "7", "start", env=env)
        self.ok("note", "scratch", "7", "--plain", "Every criterion that shows on a screen was taken.")
        self.tick_steps(7)
        os.makedirs(os.path.join(self.root, "measurements"), exist_ok=True)
        with open(os.path.join(self.root, "measurements", "2026-09-13-scratch-evidence.md"), "w",
                  encoding="utf-8") as f:
            f.write(self.EVIDENCE)

    def close_7(self, *extra, env=MACHINE):
        return self.run_pipeline("phase", "scratch", "7", "done", *extra, env=env)

    def status_7(self):
        return self.board()["phases"][7]["status"]

    def test_on_a_machine_gate_7_does_not_close_with_no_render_recorded(self):
        self.gate_7_ready()
        before = self.events_text()
        out = self.close_7()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("note scratch 7 --render desk", out.stderr)
        self.assertIn("--render elsewhere", out.stderr)
        self.assertNotIn("hold again", out.stderr)
        self.assertEqual(self.status_7(), "active")
        self.assertEqual(self.events_text(), before, "a refused close wrote to the run log")

    def test_force_does_not_pass_the_render_rule_as_at_hold_7(self):
        self.gate_7_ready()
        out = self.close_7("--force", "the user said so")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("note scratch 7 --render desk", out.stderr)
        self.assertEqual(self.status_7(), "active")

    def test_on_a_machine_a_render_recorded_either_way_closes(self):
        for args in (("--render", "desk"), ("--render", "elsewhere", "--render-differs", "static HTML, fallback fonts")):
            with self.subTest(args=args):
                self.setUp()
                self.gate_7_ready()
                self.ok("note", "scratch", "7", *args)
                out = self.close_7()
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertEqual(self.status_7(), "done")

    def test_off_a_machine_gate_7_closes_with_no_render(self):
        """Control: off a machine nothing changes."""
        self.gate_7_ready(env={})
        out = self.close_7(env={})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.status_7(), "done")

    def test_hold_7_s_refusal_keeps_its_words(self):
        """Control: the hold's message still ends telling it to hold again."""
        words = pipeline_module().render_refusal("scratch", 7, {}, machine=True, resuming=False)
        self.assertTrue(words.endswith("then hold again"), words)


class NoOriginHeadCase(w3.Wave3Case):
    """K-5: origin's default branch unknown, the advice is a command that works."""

    def origin_naming_nothing(self):
        """A checkout made by `git init` and `git remote add`, whose bare
        origin's HEAD names a branch it does not have: no local origin/HEAD,
        and `git ls-remote --symref origin HEAD` names nothing."""
        self.git("init", "-q", "-b", "main")
        self.commit("first.txt")
        bare = tempfile.TemporaryDirectory()
        self.addCleanup(bare.cleanup)
        origin = os.path.join(bare.name, "origin.git")
        self.git("init", "-q", "--bare", "-b", "nothing-here", origin, cwd=bare.name)
        self.git("remote", "add", "origin", origin)
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.on_a_feature_branch(origin)
        self.assertEqual(subprocess.run(["git", "-C", self.tmp.name, "symbolic-ref", "-q",
                                         "refs/remotes/origin/HEAD"]).returncode, 1)
        self.assertEqual(self.git("ls-remote", "--symref", "origin", "HEAD"), "")
        self.init_here()
        return origin

    def advised(self, stderr):
        """The command the message names, in backticks."""
        commands = re.findall(r"`([^`]*set-head[^`]*)`", stderr)
        self.assertTrue(commands, stderr)
        return commands[0]

    def test_the_advice_is_a_command_that_works_once_the_branch_is_named(self):
        origin = self.origin_naming_nothing()
        out = self.run_pipeline("phase", "scratch", "0", "start", env=MACHINE)
        self.assertIn("default branch is not known", out.stderr)
        self.assertNotIn("--auto", out.stderr)
        command = self.advised(out.stderr)
        filled = re.sub(r"<[^>]*>", "main", command)
        self.assertNotEqual(filled, command, "the advice names no place for the branch")
        ran = subprocess.run(filled, shell=True, cwd=self.tmp.name, capture_output=True, text=True)
        self.assertEqual(ran.returncode, 0, f"{filled}: {ran.stderr}")
        # ALYDAS-1081: Phase 0 is still running, so its restart is the second event.
        out = self.ok("phase", "scratch", "0", "start", env=MACHINE)
        self.assertNotIn("default branch is not known", out.stderr)
        self.assertEqual(self.origin_refs(origin).get(f"refs/heads/{BRANCH}"), self.git("rev-parse", "HEAD"))

    def test_the_advice_names_the_branches_origin_has(self):
        self.origin_naming_nothing()
        out = self.run_pipeline("phase", "scratch", "0", "start", env=MACHINE)
        self.assertIn("main", out.stderr.split("default branch is not known", 1)[1])

    def test_an_origin_that_cannot_be_reached_is_named_as_that(self):
        self.origin_naming_nothing()
        self.git("remote", "set-url", "origin", os.path.join(self.tmp.name, "gone.git"))
        out = self.run_pipeline("phase", "scratch", "0", "start", env=MACHINE)
        self.assertIn("could not be reached", out.stderr)
        self.assertIn("does not appear to be a git repository", out.stderr)
        self.assertNotIn("--auto", out.stderr)

    def test_an_unreachable_origin_s_credentials_are_not_printed(self):
        """git 2.40 strips them itself; an older git, or another message, may
        not, so the reason is fed git's words with the token still in them."""
        pipeline = pipeline_module()
        said = subprocess.CompletedProcess([], 128, "", "fatal: unable to access "
                                           "'https://user:s3cr3t-t0k3n@example.invalid/x.git/': no route\n")
        real = pipeline.git_here
        pipeline.git_here = lambda *args, **kwargs: said
        try:
            reason = pipeline.default_unknown_reason()
        finally:
            pipeline.git_here = real
        self.assertIn("could not be reached", reason)
        self.assertIn("https://example.invalid/x.git/", reason)
        self.assertNotIn("s3cr3t-t0k3n", reason)

    def test_origin_that_names_its_head_is_asked_and_pushed_to(self):
        """Control: with no local origin/HEAD, the pipeline asks origin itself."""
        origin = self.repo_with_origin()
        self.on_a_feature_branch(origin)
        self.git("remote", "set-head", "origin", "--delete")
        self.init_here()
        out = self.ok("phase", "scratch", "0", "start", env=MACHINE)
        self.assertNotIn("default branch is not known", out.stderr)
        self.assertEqual(self.origin_refs(origin).get(f"refs/heads/{BRANCH}"), self.git("rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
