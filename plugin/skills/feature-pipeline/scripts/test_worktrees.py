#!/usr/bin/env python3
"""`pipeline.py worktree` and `sweep`: a run removes the worktrees it made.

On 2026-12-20 the disk was down to 2.6 GB free: 44 worktrees from two merged
runs, about 2 GB each, because nothing removed them. Rulings (Sachit,
2026-12-20): only a worktree the run recorded is ever removed, never one found
by name or git history; it goes only when its commit is in the target, nothing
is uncommitted, it is not locked, no process works in it and it still has the
branch it was recorded with; a merged run's feature worktree may lose that
run's own board files first, and nothing else; never `--force`.

Every test runs pipeline.py as a subprocess against real git repositories in
a temporary directory: a bare origin, its main checkout, the run's feature
checkout and the worktrees the run makes. No desk is reachable.

  python3 -m unittest test_worktrees -v

Python 3.9+, stdlib only.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from test_credentials import CREDENTIALS_VARIABLE
from test_heartbeat import PIPELINE, PROXY_VARIABLES, TOKEN_VARIABLE, URL_VARIABLE, WORK_ITEM_VARIABLE

SLUG = "tidy"
DATE = "2026-12-20"
BOARD = f"docs/superpowers/boards/{DATE}-{SLUG}"

# A git that logs every call, then runs the real one.
LOGGING_GIT = '''#!{python}
import json, os, sys
with open({log!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
os.execv({git!r}, [{git!r}] + sys.argv[1:])
'''


def git(*args, cwd=None):
    out = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True)
    if out.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {out.stderr}")
    return out.stdout.strip()


def real(path):
    return os.path.realpath(path)


class Worktrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = real(self.tmp.name)
        self.origin = os.path.join(base, "origin.git")
        self.repo = os.path.join(base, "repo")
        self.lead = os.path.join(base, "lead")
        git("init", "-q", "--bare", "-b", "main", self.origin)
        git("init", "-q", "-b", "main", self.repo)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=self.repo)
        self.commit(self.repo, "README", "first\n")
        git("remote", "add", "origin", self.origin, cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        git("remote", "set-head", "origin", "main", cwd=self.repo)
        git("worktree", "add", "-q", "-b", "feat", self.lead, "main", cwd=self.repo)
        self.git_log = os.path.join(base, "git-calls.jsonl")
        bin_dir = os.path.join(base, "bin")
        os.makedirs(bin_dir)
        real_git = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
        with open(os.path.join(bin_dir, "git"), "w", encoding="utf-8") as f:
            f.write(LOGGING_GIT.format(python=sys.executable, log=self.git_log, git=real_git))
        os.chmod(os.path.join(bin_dir, "git"), 0o755)
        self.path = bin_dir + os.pathsep + os.environ.get("PATH", "")
        self.store = os.path.join(base, "no-credentials.json")
        out = self.pipeline(self.lead, "init", SLUG, "--title", "Tidy", "--goal", "A scratch run.", "--date", DATE)
        self.assertEqual(out.returncode, 0, out.stderr)

    def tearDown(self):
        self.assertNoForce()

    # ---------- helpers ----------

    def pipeline(self, cwd, *args):
        environment = dict(os.environ)
        for name in (URL_VARIABLE, TOKEN_VARIABLE, WORK_ITEM_VARIABLE, "CLAUDE_CODE_SESSION_ID") + PROXY_VARIABLES:
            environment.pop(name, None)
        environment[CREDENTIALS_VARIABLE] = self.store
        environment["PATH"] = self.path
        return subprocess.run([sys.executable, PIPELINE] + list(args), capture_output=True, text=True,
                              cwd=cwd, env=environment, timeout=120)

    def commit(self, where, name, text):
        with open(os.path.join(where, name), "w", encoding="utf-8") as f:
            f.write(text)
        git("add", name, cwd=where)
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
            "commit", "-q", "-m", name, cwd=where)

    def wave(self, name, merged=True, record=True, role="wave"):
        """A worktree on branch slice-<name>, one commit on it, merged into the run's branch."""
        where = os.path.join(real(self.tmp.name), name)
        git("worktree", "add", "-q", "-b", f"slice-{name}", where, "feat", cwd=self.lead)
        self.commit(where, f"{name}.txt", name + "\n")
        if merged:
            git("-c", "user.name=Test", "-c", "user.email=test@example.com", "merge", "-q", "--no-edit",
                f"slice-{name}", cwd=self.lead)
        if record:
            out = self.pipeline(self.lead, "worktree", SLUG, "record", where, "--role", role)
            self.assertEqual(out.returncode, 0, out.stderr)
        return where

    def clean(self):
        out = self.pipeline(self.lead, "worktree", SLUG, "clean")
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def worktrees(self):
        listed = git("worktree", "list", "--porcelain", cwd=self.repo)
        return {real(l[len("worktree "):]) for l in listed.splitlines() if l.startswith("worktree ")}

    def ledger(self, where=None):
        with open(os.path.join(where or self.lead, BOARD + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def assertNoForce(self):
        if not os.path.exists(self.git_log):
            return
        with open(self.git_log, encoding="utf-8") as f:
            for line in f:
                args = json.loads(line)
                if "worktree" in args and "remove" in args:
                    self.assertNotIn("--force", args)
                    self.assertNotIn("-f", args)

    # ---------- record ----------

    def test_init_records_the_run_s_own_checkout_as_its_feature_worktree(self):
        self.assertEqual(self.ledger()["worktrees"], [{"path": self.lead, "branch": "feat", "role": "feature"}])

    def test_init_in_the_main_checkout_records_nothing(self):
        out = self.pipeline(self.repo, "init", "other", "--title", "O", "--goal", "G", "--date", DATE)
        self.assertEqual(out.returncode, 0, out.stderr)
        with open(os.path.join(self.repo, f"docs/superpowers/boards/{DATE}-other.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["worktrees"], [])

    def test_record_refuses_a_folder_that_is_not_a_worktree_and_the_main_checkout(self):
        loose = os.path.join(real(self.tmp.name), "loose")
        os.makedirs(loose)
        out = self.pipeline(self.lead, "worktree", SLUG, "record", loose)
        self.assertEqual(out.returncode, 2)
        self.assertIn("not a worktree of this repository", out.stderr)
        out = self.pipeline(self.lead, "worktree", SLUG, "record", self.repo)
        self.assertEqual(out.returncode, 2)
        self.assertIn("main checkout", out.stderr)
        self.assertEqual(len(self.ledger()["worktrees"]), 1)

    def test_record_keeps_the_branch_and_role_and_one_entry_per_path(self):
        where = self.wave("a", role="review")
        out = self.pipeline(self.lead, "worktree", SLUG, "record", where, "--role", "review")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.ledger()["worktrees"][1:], [{"path": where, "branch": "slice-a", "role": "review"}])

    # ---------- clean, at Finish ----------

    def test_clean_removes_a_merged_recorded_worktree_and_keeps_its_branch(self):
        where = self.wave("a")
        said = self.clean()
        self.assertIn(f"removed {where}", said)
        self.assertNotIn(where, self.worktrees())
        self.assertFalse(os.path.exists(where))
        self.assertEqual(git("branch", "--list", "slice-a", cwd=self.repo).strip(" *"), "slice-a")

    def test_clean_never_removes_the_feature_checkout(self):
        self.clean()
        self.assertIn(self.lead, self.worktrees())

    def test_clean_keeps_a_worktree_whose_commit_is_not_in_the_run_s_branch(self):
        where = self.wave("a", merged=False)
        said = self.clean()
        self.assertIn(f"kept {where}: its commit is not in refs/heads/feat", said)
        self.assertIn(where, self.worktrees())

    def test_clean_keeps_a_worktree_with_an_uncommitted_file(self):
        where = self.wave("a")
        with open(os.path.join(where, "scratch.txt"), "w") as f:
            f.write("x")
        said = self.clean()
        self.assertIn(f"kept {where}: 1 uncommitted or untracked file, e.g. scratch.txt", said)
        self.assertTrue(os.path.exists(os.path.join(where, "scratch.txt")))

    def test_clean_keeps_a_worktree_with_a_changed_board_file_at_finish(self):
        where = self.wave("a")
        os.makedirs(os.path.join(where, "docs/superpowers/boards"), exist_ok=True)
        with open(os.path.join(where, BOARD + ".json"), "w") as f:
            f.write("{}")
        said = self.clean()
        self.assertIn(f"kept {where}: 1 uncommitted", said)

    def test_clean_keeps_a_locked_worktree(self):
        where = self.wave("a")
        git("worktree", "lock", where, cwd=self.repo)
        self.assertIn(f"kept {where}: it is locked", self.clean())

    def test_clean_keeps_a_worktree_a_process_works_in(self):
        where = self.wave("a")
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=os.path.join(where))
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        self.assertIn(f"kept {where}: a process is working in it", self.clean())
        self.assertIn(where, self.worktrees())

    def test_clean_keeps_a_worktree_whose_branch_changed_since_it_was_recorded(self):
        where = self.wave("a")
        git("switch", "-q", "-c", "something-else", cwd=where)
        self.assertIn(f"kept {where}: it was recorded on slice-a and now has something-else", self.clean())

    def test_clean_never_touches_a_clean_worktree_it_did_not_record(self):
        foreign = self.wave("b", record=False)
        mine = self.wave("a")
        said = self.clean()
        self.assertIn(f"removed {mine}", said)
        self.assertNotIn(foreign, said)
        self.assertIn(foreign, self.worktrees())

    def test_clean_counts_and_logs_what_it_did(self):
        self.wave("a")
        kept = self.wave("b", merged=False)
        said = self.clean()
        self.assertIn("removed 1 worktree, kept 1", said)
        with open(os.path.join(self.lead, BOARD + ".events.jsonl"), encoding="utf-8") as f:
            logged = f.read()
        self.assertIn(f"kept {kept}: its commit is not in refs/heads/feat", logged)

    def test_a_worktree_removed_by_hand_is_passed_over(self):
        where = self.wave("a")
        git("worktree", "remove", where, cwd=self.repo)
        said = self.clean()
        self.assertNotIn(where, said)
        self.assertIn("removed 0 worktrees, kept 0", said)

    # ---------- sweep, at the next run's Phase 0 ----------

    def merge_run(self):
        """Commit the board on the run's branch, merge it into main and push,
        then let the board drift in the feature checkout as a finished run's does."""
        git("add", "docs", cwd=self.lead)
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
            "commit", "-q", "-m", "board", cwd=self.lead)
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "merge", "-q", "--no-edit", "feat",
            cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        with open(os.path.join(self.lead, BOARD + ".events.jsonl"), "a", encoding="utf-8") as f:
            f.write('{"event": "after the last commit"}\n')
        next_run = os.path.join(real(self.tmp.name), "next")
        git("fetch", "-q", "origin", cwd=self.repo)
        git("worktree", "add", "-q", "-b", "next", next_run, "origin/main", cwd=self.repo)
        return next_run

    def sweep(self, where):
        out = self.pipeline(where, "sweep")
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_sweep_removes_a_merged_run_s_worktrees_and_discards_only_its_board_drift(self):
        wave = self.wave("a")
        next_run = self.merge_run()
        said = self.sweep(next_run)
        self.assertIn(f"removed {self.lead}", said)
        self.assertIn(f"removed {wave}", said)
        self.assertIn("swept: removed 2 worktrees, kept 0", said)
        self.assertNotIn(self.lead, self.worktrees())
        self.assertEqual(git("branch", "--list", "feat", cwd=self.repo).strip(" *+"), "feat")

    def test_sweep_keeps_a_merged_feature_worktree_with_any_other_change(self):
        next_run = self.merge_run()
        with open(os.path.join(self.lead, "notes.txt"), "w") as f:
            f.write("mine")
        said = self.sweep(next_run)
        self.assertIn(f"kept {self.lead}: 1 uncommitted or untracked file, e.g. notes.txt", said)
        with open(os.path.join(self.lead, BOARD + ".events.jsonl"), encoding="utf-8") as f:
            self.assertIn("after the last commit", f.read())

    def test_sweep_keeps_a_feature_worktree_with_another_run_s_board_file(self):
        next_run = self.merge_run()
        os.makedirs(os.path.join(self.lead, "docs/superpowers/boards"), exist_ok=True)
        with open(os.path.join(self.lead, f"docs/superpowers/boards/{DATE}-other.json"), "w") as f:
            f.write("{}")
        self.assertIn(f"kept {self.lead}: 1 uncommitted", self.sweep(next_run))

    def test_sweep_leaves_a_run_that_has_not_reached_main(self):
        # The run's ledger is on its own branch only, so the next checkout never reads it,
        # though its worktrees sit at commits main already has.
        next_run = os.path.join(real(self.tmp.name), "next")
        git("worktree", "add", "-q", "-b", "next", next_run, "main", cwd=self.repo)
        said = self.sweep(next_run)
        self.assertIn("swept: removed 0 worktrees, kept 0", said)
        self.assertIn(self.lead, self.worktrees())

    def test_sweep_keeps_a_merged_run_s_worktree_a_process_works_in(self):
        next_run = self.merge_run()
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=self.lead)
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        self.assertIn(f"kept {self.lead}: a process is working in it", self.sweep(next_run))

    def test_sweep_never_removes_the_checkout_it_runs_in(self):
        self.merge_run()
        said = self.sweep(self.lead)
        self.assertIn(f"kept {self.lead}: it is the checkout this command runs in", said)


if __name__ == "__main__":
    unittest.main()
