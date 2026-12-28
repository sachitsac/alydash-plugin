#!/usr/bin/env python3
"""`pipeline.py watch-pr`: after Gate 8 a run stays with its pull request's checks.

ALYDAS-1049. Every case runs `pipeline.py` as a real process in a scratch
repository whose origin is a bare repository under the case's own temp
directory, against the stub desk of `test_heartbeat` and a stand-in `gh` that
keeps GitHub's state in one file and writes down every call. Nothing here can
reach GitHub, a desk or a real remote.

  python3 -m unittest test_watch -v

Python 3.9+, stdlib only.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import watch_rules  # noqa: E402
from test_heartbeat import (PIPELINE, PROXY_VARIABLES, RUN_VARIABLES, TOKEN_VARIABLE, URL_VARIABLE,  # noqa: E402
                            WORK_ITEM_VARIABLE, HoldHelpers, Listener, ScratchRunCase)

BRANCH = "feature/alydas-135-s6"
PR = 41
TESTS = "tests"
BROWSER = "browser tests"
PART = "browser tests, part 2"
LOG = "\n".join([
    "2026-12-27T10:00:00.0000000Z   1) [desk] \u203a e2e/run-page.spec.ts:12:3 \u203a the page draws",
    "2026-12-27T10:00:00.1000000Z     Error: expect(locator).toBeVisible() failed",
    "2026-12-27T10:00:00.2000000Z   4 passed (1.2m)",
    "2026-12-27T10:00:00.3000000Z ##[error]Process completed with exit code 1.",
])

# The stand-in GitHub. `state.json` holds what it says; `calls.jsonl` what was
# asked. A re-run request moves the run on to its next attempt, in progress,
# as GitHub's does; the test then says how that attempt ended.
FAKE_GH = '''#!{python}
import json, os, sys
base = {base!r}
args = sys.argv[1:]
def asked():
    with open(os.path.join(base, "calls.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(args) + "\\n")
# A re-run is written down once it is in the state, so a case that saw the call may change the state.
if not args[-1].endswith("/rerun-failed-jobs"):
    asked()
with open(os.path.join(base, "state.json"), encoding="utf-8") as f:
    state = json.load(f)
def out(value):
    sys.stdout.write(value if isinstance(value, str) else json.dumps(value)); sys.exit(0)
def refuse(status, words):
    sys.stderr.write("gh: " + words + " (HTTP " + str(status) + ")\\n"); sys.exit(1)
if state.get("down"):
    refuse(502, "Bad Gateway")
if args[:2] == ["pr", "view"]:
    out({{"number": {pr}, "state": "OPEN"}})
if args[:2] == ["auth", "token"]:
    refuse(500, "no token here")
if args[:1] != ["api"]:
    sys.stderr.write("unexpected gh " + " ".join(args)); sys.exit(1)
rest = args[1:]
method = "GET"
if "--method" in rest:
    at = rest.index("--method"); method = rest[at + 1]; del rest[at:at + 2]
path = next(a for a in rest if a.startswith("repos/")).replace("repos/{{owner}}/{{repo}}/", "").split("?")[0]
pull = state["pull"]
def save():
    with open(os.path.join(base, "state.json.gh"), "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(os.path.join(base, "state.json.gh"), os.path.join(base, "state.json"))
page = next((a.split("&page=")[1] for a in rest if "&page=" in a), "1")
if method == "GET" and path == "pulls/14":
    out(state["other"])
if path.startswith("rules/") and state.get("noRules"):
    refuse(403, state["noRules"])
if method == "GET" and path == "branches/main":
    classic = state.get("classic") or []
    out({{"name": "main", "protection": {{"enabled": bool(classic), "required_status_checks": {{"enforcement_level": "everyone" if classic else "off",
         "contexts": classic, "checks": []}}}}}})
if path.startswith("actions/") and state.get("noActions"):
    refuse(403, "Resource not accessible by integration")
if method == "GET" and path == "pulls/{pr}":
    out(pull)
if method == "GET" and path.startswith("rules/branches/"):
    out([{{"type": "required_status_checks", "parameters": {{"strict_required_status_checks_policy": False,
         "required_status_checks": [{{"context": c}} for c in state["required"]]}}}}])
if method == "GET" and path == "actions/runs":
    out({{"workflow_runs": [dict({{k: v for k, v in r.items() if k != "jobs"}}, head_sha=pull["head"]["sha"]) for r in state["runs"]]}})
for r in state["runs"]:
    if method == "GET" and path == "actions/runs/%s/jobs" % r["id"]:
        out({{"jobs": r["jobs"][(int(page) - 1) * 100:int(page) * 100]}})
    if method == "POST" and path == "actions/runs/%s/rerun-failed-jobs" % r["id"]:
        r["run_attempt"] += 1; r["status"] = "in_progress"; r["conclusion"] = None
        for j in r["jobs"]:
            if j["conclusion"] != "success":
                j["conclusion"] = None; j["status"] = "in_progress"
        save(); asked(); out("")
    for j in r["jobs"]:
        if method == "GET" and path == "actions/jobs/%s/logs" % j["id"]:
            out(j.get("log", ""))
if path == "issues/{pr}/labels" and method == "POST":
    if state.get("noLabels"):
        refuse(403, "Resource not accessible by integration")
    pull["labels"].append({{"name": "alydash-watching"}}); save(); out(pull["labels"])
if path == "issues/{pr}/labels/alydash-watching" and method == "DELETE":
    pull["labels"] = [l for l in pull["labels"] if l["name"] != "alydash-watching"]; save(); out([])
refuse(404, "Not Found " + method + " " + path)
'''


def job(job_id, name, conclusion, log=""):
    return {"id": job_id, "name": name, "status": "completed" if conclusion else "in_progress", "conclusion": conclusion, "log": log}


def workflow(run_id, name, jobs, attempt=1, conclusion="success"):
    return {"id": run_id, "workflow_id": run_id * 10, "name": name, "event": "pull_request", "run_attempt": attempt,
            "created_at": "2026-12-27T10:00:00Z", "status": "completed" if conclusion else "in_progress",
            "conclusion": conclusion, "jobs": jobs}


class WatchHarness(HoldHelpers, ScratchRunCase):
    """Phase 9 running on a pushed feature branch, its pull request open on the stand-in GitHub."""

    def setUp(self):
        super().setUp()
        self.origin = self.repo_with_origin()
        self.on_a_feature_branch(self.origin)
        self.init_scratch("--hold", "none")
        self.edit_board(self.at_finish)
        with open(os.path.join(self.root, "handoffs-made"), "w") as f:
            f.write("")
        os.makedirs(os.path.join(self.root, "handoffs"))
        with open(os.path.join(self.root, "handoffs", "2026-09-13-scratch-resume.md"), "w") as f:
            f.write("# Resume\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "the work")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.gh_dir = os.path.join(self.tmp.name, ".git", "stand-in")
        os.makedirs(os.path.join(self.gh_dir, "bin"))
        gh = os.path.join(self.gh_dir, "bin", "gh")
        with open(gh, "w", encoding="utf-8") as f:
            f.write(FAKE_GH.format(python=sys.executable, base=self.gh_dir, pr=PR))
        os.chmod(gh, 0o755)
        self.github(pull={"number": PR, "state": "open", "merged": False, "mergeable": True, "mergeable_state": "blocked",
                          "labels": [], "head": {"sha": self.origin_head(), "ref": BRANCH}, "base": {"ref": "main"}},
                    required=[TESTS, BROWSER], runs=[self.running()])

    @staticmethod
    def at_finish(run):
        for p in run["phases"]:
            p["status"] = "active" if p["n"] == 9 else "done"
            p["steps"] = []
        run["phases"][9]["plain"] = "The pull request is open."
        run["phases"][9]["started"] = "2026-12-27T09:00:00.000Z"

    # ---------- the ledger and the log ----------

    def edit_board(self, change):
        path = os.path.join(self.root, "boards", "2026-09-13-scratch.json")
        with open(path, encoding="utf-8") as f:
            run = json.load(f)
        change(run)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(run, f)

    def notes(self, *kinds):
        return [e.get("note") or "" for e in map(json.loads, self.events_text().splitlines()) if not kinds or e["event"] in kinds]

    # ---------- the stand-in GitHub ----------

    def github(self, **parts):
        path = os.path.join(self.gh_dir, "state.json")
        state = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                state = json.load(f)
        state.update(parts)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(path + ".new", path)

    def github_now(self):
        with open(os.path.join(self.gh_dir, "state.json"), encoding="utf-8") as f:
            return json.load(f)

    def pull(self, **parts):
        self.github(pull=dict(self.github_now()["pull"], **parts))

    def calls(self, *containing):
        path = os.path.join(self.gh_dir, "calls.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            lines = [" ".join(json.loads(line)) for line in f if line.strip()]
        return [line for line in lines if all(part in line for part in containing)]

    def passes(self):
        return len(self.calls(f"pulls/{PR}"))

    @staticmethod
    def running():
        return workflow(7, "Deploy", [job(71, TESTS, None)], conclusion=None)

    @staticmethod
    def green(attempt=1):
        return workflow(7, "Deploy", [job(71, TESTS, "success"), job(72, PART, "success"), job(73, BROWSER, "success")], attempt)

    run_id = 7   # a push is a new run on GitHub, with a number of its own

    def red(self, attempt=1, log=LOG):
        return workflow(self.run_id, "Deploy", [job(71, TESTS, "success"), job(72, PART, "failure", log), job(73, BROWSER, "failure", "##[error]a part failed")],
                        attempt, "failure")

    def origin_head(self):
        return self.git("rev-parse", BRANCH, cwd=self.origin)

    # ---------- the command ----------

    def env(self, desk=None, **more):
        env = {name: value for name, value in os.environ.items()
               if name not in (URL_VARIABLE, TOKEN_VARIABLE, WORK_ITEM_VARIABLE, "ALYDASH_CREDENTIALS", "CLAUDE_PLUGIN_DATA",
                               "CLAUDE_CODE_SESSION_ID") + PROXY_VARIABLES + RUN_VARIABLES}
        env.update({"PATH": os.path.join(self.gh_dir, "bin") + os.pathsep + env["PATH"], "PIPELINE_WATCH_INTERVAL": "0.1",
                    "GIT_AUTHOR_NAME": "Scratch", "GIT_AUTHOR_EMAIL": "scratch@example.invalid",
                    "GIT_COMMITTER_NAME": "Scratch", "GIT_COMMITTER_EMAIL": "scratch@example.invalid"})
        if desk is not None:
            env.update(self.desk_env(desk))
        env.update(more)
        return env

    def start_watch(self, *extra, desk=None, **more):
        proc = subprocess.Popen([sys.executable, PIPELINE, "--root", self.root, "watch-pr", "scratch", "--pr", str(PR), *extra],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.tmp.name, env=self.env(desk, **more))
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc

    def watch(self, *extra, desk=None, **more):
        return self.finish(self.start_watch(*extra, desk=desk, **more))

    def pipeline(self, *args, desk=None, **more):
        out = subprocess.run([sys.executable, PIPELINE, "--root", self.root, *args], capture_output=True, text=True,
                             cwd=self.tmp.name, env=self.env(desk, **more), timeout=60)
        return out.returncode, out.stdout, out.stderr

    def after_a_pass(self, proc):
        """Once the watch has looked again: whatever changed before this call has been seen."""
        seen = self.passes()
        self.wait_for("two more looks", lambda: self.passes() >= seen + 2 or proc.poll() is not None)


class QuietWatch(WatchHarness):
    """S1. It waits, says nothing, and says how it ended."""

    def test_every_required_check_green_and_mergeable_ends_0_and_the_log_says_ci_passed(self):
        self.github(runs=[self.green()])
        with Listener() as desk:
            code, out, err = self.watch(desk=desk)
            self.assertEqual(code, 0, out + err)
            told = [e["note"] for body in desk.bodies() for e in body.get("ledger", {}).get("log", []) if "note" in e] + [json.dumps(desk.bodies()[-1])]
            self.assertTrue(any("CI passed" in note for note in told), told[-1][:500])
        self.assertTrue(any("CI passed" in note and f"#{PR}" in note for note in self.notes()), self.notes())
        self.assertEqual(self.board()["watch"]["state"], "over")
        self.assertEqual(self.github_now()["pull"]["labels"], [], "the label goes when the watch ends")

    def test_unchanged_checks_wake_nobody(self):
        proc = self.start_watch()
        self.wait_for("the first look", lambda: self.passes() >= 1)
        self.wait_for("the label", lambda: self.github_now()["pull"]["labels"])
        # The opening's own line is written after the label is on.
        self.after_a_pass(proc)
        before = self.events_text()
        seen = self.passes()
        self.wait_for("ten more looks", lambda: self.passes() >= seen + 10)
        self.assertIsNone(proc.poll(), "the watch ended although nothing changed")
        self.assertEqual(self.events_text(), before, "a look with nothing new wrote on the run log")
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertEqual(out.strip().splitlines()[1:], [], "a look with nothing new printed")

    def test_the_label_taken_off_ends_the_watch_on_the_next_look(self):
        proc = self.start_watch()
        self.wait_for("the label", lambda: self.github_now()["pull"]["labels"])
        self.after_a_pass(proc)
        seen = self.passes()
        self.pull(labels=[])
        code, out, err = self.finish(proc)
        self.assertEqual(code, 10, out + err)
        self.assertLessEqual(self.passes() - seen, 2, "one look to see it, and at most one already on its way")
        self.assertTrue(any("a person took over" in note for note in self.notes()), self.notes())

    def test_a_label_github_will_not_take_is_said_and_its_absence_ends_nothing(self):
        self.github(noLabels=True)
        proc = self.start_watch()
        self.wait_for("a few looks", lambda: self.passes() >= 4)
        self.assertIsNone(proc.poll())
        self.assertTrue(any("label" in note for note in self.notes()))
        self.github(runs=[self.green()])
        self.assertEqual(self.finish(proc)[0], 0)

    def test_merged_ends_0_and_closed_ends_10(self):
        self.pull(state="closed", merged=True)
        self.assertEqual(self.watch()[0], 0)
        self.assertTrue(any("merged" in note for note in self.notes()))
        self.edit_board(lambda run: run.pop("watch"))
        self.pull(state="closed", merged=False)
        self.assertEqual(self.watch()[0], 10)

    def test_the_time_limit_ends_11(self):
        code, out, err = self.watch("--hours", "0.0001")
        self.assertEqual(code, 11, out + err)
        self.assertTrue(any("time limit" in note for note in self.notes()))

    def test_without_the_actions_permission_it_ends_12_at_once_and_says_what_to_accept(self):
        self.github(noActions=True)
        code, out, err = self.watch()
        self.assertEqual(code, 12, out + err)
        self.assertIn("Actions", out + err)

    def test_without_the_actions_permission_github_s_own_clean_is_enough(self):
        self.github(noActions=True)
        self.pull(mergeable_state="clean")
        self.assertEqual(self.watch()[0], 0)

    def test_github_down_for_a_moment_is_waited_out(self):
        self.github(down=True)
        proc = self.start_watch()
        time.sleep(1)
        self.assertIsNone(proc.poll())
        self.github(down=False, runs=[self.green()])
        self.assertEqual(self.finish(proc)[0], 0)

    def test_mergeable_not_worked_out_yet_is_waited_on(self):
        self.github(runs=[self.green()])
        self.pull(mergeable=None, mergeable_state="unknown")
        proc = self.start_watch()
        self.wait_for("a few looks", lambda: self.passes() >= 5)
        self.assertIsNone(proc.poll())
        self.pull(mergeable=True, mergeable_state="clean")
        self.assertEqual(self.finish(proc)[0], 0)

    def test_it_is_refused_before_finish_and_beside_another_watch(self):
        proc = self.start_watch()
        self.wait_for("the first look", lambda: self.passes() >= 1)
        code, _, err = self.watch()
        self.assertEqual(code, 2, err)
        # The runner reads this lock by its name.
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, ".git", "alydash-watch-scratch.lock")))
        proc.kill()
        proc.wait()
        self.edit_board(lambda run: run["phases"][9].update(status="pending"))
        self.assertEqual(self.watch()[0], 2)


class FailedJob(WatchHarness):
    """S2. Run again once; a pass after is a flake, a second failure is real."""

    def test_a_job_that_passes_when_run_again_is_a_flake_named_with_its_spec(self):
        self.github(runs=[self.red()])
        proc = self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))
        self.after_a_pass(proc)
        self.assertIsNone(proc.poll(), "the first failure woke the session")
        self.github(runs=[self.green(attempt=2)])
        code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.calls("rerun-failed-jobs")), 1)
        flakes = [note for note in self.notes() if "flake" in note]
        self.assertTrue(any("e2e/run-page.spec.ts" in note and PART in note for note in flakes), flakes)

    def test_it_is_not_asked_again_while_its_run_is_still_going(self):
        going = self.red()
        going.update(status="in_progress", conclusion=None)
        self.github(runs=[going])
        proc = self.start_watch()
        self.wait_for("a few looks", lambda: self.passes() >= 5)
        self.assertEqual(self.calls("rerun-failed-jobs"), [])
        proc.kill()

    def test_a_job_that_fails_twice_ends_8_with_its_name_and_its_lines(self):
        self.github(runs=[self.red()])
        proc = self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))
        self.after_a_pass(proc)
        self.github(runs=[self.red(attempt=2)])
        code, out, err = self.finish(proc)
        self.assertEqual(code, 8, out + err)
        self.assertIn(PART, out)
        self.assertIn("toBeVisible() failed", out)
        self.assertIn("e2e/run-page.spec.ts:12:3", out)
        self.assertEqual(len(self.calls("rerun-failed-jobs")), 1)
        watch = self.board()["watch"]
        self.assertEqual((watch["state"], watch["handed"]["why"]), ("handed", "fix"))
        self.assertTrue(self.github_now()["pull"]["labels"], "the label stays while the run fixes it")

    def test_a_watch_started_again_does_not_ask_for_a_second_re_run(self):
        self.github(runs=[self.red()])
        proc = self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))
        self.after_a_pass(proc)
        proc.kill()
        proc.wait()
        self.github(runs=[self.red(attempt=2)])
        self.assertEqual(self.watch()[0], 8)
        self.assertEqual(len(self.calls("rerun-failed-jobs")), 1)

    def test_a_failure_in_a_workflow_with_no_required_job_is_left_alone(self):
        self.github(runs=[self.green(), workflow(9, "Nightly", [job(91, "extra", "failure")], conclusion="failure")])
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.calls("rerun-failed-jobs"), [])


class Handed(WatchHarness):
    """A watch that handed over a job that failed twice."""

    def fail_twice(self, *extra, desk=None, **more):
        self.github(runs=[self.red()])
        asked = len(self.calls("rerun-failed-jobs"))
        proc = self.start_watch(*extra, desk=desk, **more)
        self.wait_for("the re-run", lambda: len(self.calls("rerun-failed-jobs")) > asked or proc.poll() is not None)
        self.github(runs=[self.red(attempt=2)])
        return proc

    def handed_a_failure(self):
        code, out, err = self.finish(self.fail_twice())
        self.assertEqual(code, 8, out + err)

    def write(self, name, text="x\n"):
        full = os.path.join(self.tmp.name, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def fix(self, *names):
        for name in names or ("src/fix.txt",):
            self.write(name, f"{name} {time.monotonic()}\n")
            self.git("add", "-f", name)
        self.git("commit", "-q", "-m", "fix: the page draws")
        return self.git("rev-parse", "HEAD")

    def push(self, **more):
        return self.watch("--push", **more)

    def undo(self, to):
        """The branch back at `to`, its board files left as they are."""
        self.git("reset", "-q", to)
        self.git("checkout", "-q", "--", ".", ":!docs")
        self.git("clean", "-fdq", "--", ".", ":!docs")


class ThePush(Handed):
    """S3. One commit, and never a workflow, the hooks' config or a hook script."""

    def test_the_fix_goes_up_as_one_commit_and_is_logged_as_what_went_wrong(self):
        self.handed_a_failure()
        before = self.origin_head()
        sha = self.fix()
        code, out, err = self.push()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.origin_head(), sha)
        self.assertEqual(self.git("rev-list", "--count", f"{before}..{sha}"), "1")
        wrong = self.notes("wrong")
        self.assertTrue(any(PART in note and "fix: the page draws" in note for note in wrong), wrong)
        self.assertEqual((self.board()["watch"]["state"], self.board()["watch"]["fixes"]), ("pushed", 1))
        # On the phase too, where the board draws what went wrong.
        self.assertTrue(any(PART in one and "fix: the page draws" in one for one in self.board()["phases"][9]["wrong"]))
        # The same head has not been watched yet, so a second push has nothing to push for.
        self.fix("src/more.txt")
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), sha)

    def test_the_push_counts_the_fixes_itself(self):
        """The watch asks before it hands over one too many; a ledger that says otherwise still gets no push."""
        self.handed_a_failure()
        before = self.origin_head()
        self.fix()
        self.edit_board(lambda run: run["watch"].update(fixes=1))
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("the fixes are spent", err)
        self.assertEqual(self.origin_head(), before)

    def test_a_workflow_the_hooks_config_and_a_hook_script_are_each_refused(self):
        self.write("lefthook.yml", "pre-push:\n  commands:\n    skip:\n      run: sh scripts/pre-push-skip.sh || true\n")
        self.write("scripts/pre-push-skip.sh", "exit 0\n")
        self.git("add", "lefthook.yml", "scripts/pre-push-skip.sh")
        self.git("commit", "-q", "-m", "hooks")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH})
        self.handed_a_failure()
        before = self.origin_head()
        for name in (".github/workflows/deploy.yml", "lefthook.yml", "scripts/pre-push-skip.sh", ".husky/pre-push"):
            with self.subTest(name):
                self.fix("src/fix.txt", name)
                code, out, err = self.push()
                self.assertEqual(code, 2, out + err)
                self.assertIn(name, err)
                self.assertEqual(self.origin_head(), before)
                self.undo(before)
                self.assertEqual(self.board()["watch"]["fixes"], 0)

    def test_deleting_or_moving_a_workflow_is_refused_too(self):
        self.write(".github/workflows/deploy.yml", "on: push\n")
        self.git("add", ".github")
        self.git("commit", "-q", "-m", "ci")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH})
        self.handed_a_failure()
        before = self.origin_head()
        self.git("mv", ".github/workflows/deploy.yml", "deploy.yml")
        self.git("commit", "-q", "-m", "fix")
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), before)

    def test_two_commits_are_refused_and_a_board_commit_beside_the_fix_is_not_one(self):
        self.handed_a_failure()
        before = self.origin_head()
        self.fix("src/one.txt")
        self.fix("src/two.txt")
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("one commit", err)
        self.assertEqual(self.origin_head(), before)
        self.git("reset", "-q", "--soft", before)
        self.git("commit", "-q", "-m", "fix: both")
        self.git("add", "docs/boards")
        self.git("commit", "-q", "-m", "chore: board", "--allow-empty")
        self.assertEqual(self.push()[0], 0)

    def test_nothing_is_pushed_when_nothing_was_handed_over(self):
        before = self.origin_head()
        self.fix()
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), before)

    def test_a_branch_someone_else_pushed_to_is_never_forced(self):
        self.handed_a_failure()
        start = self.git("rev-parse", "HEAD")
        theirs = self.fix("src/theirs.txt")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.undo(start)
        self.fix("src/ours.txt")
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("someone else", err)
        self.assertEqual(self.origin_head(), theirs)

    def test_a_board_write_does_not_reach_origin_once_a_watch_has_opened(self):
        self.handed_a_failure()
        before = self.origin_head()
        code, out, err = self.pipeline("log", "scratch", "machine paused", "--kind", "paused", "--commit")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.pipeline("phase", "scratch", "9", "start", ALYDASH_RUN_START="start-1")[0], 0)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), before, "the control: the board was committed here")
        self.assertEqual(self.origin_head(), before)


class TheLimit(Handed):
    """S4. After one fix the next real failure is a person's to rule on."""

    def after_one_fix(self):
        self.handed_a_failure()
        sha = self.fix()
        self.assertEqual(self.push()[0], 0)
        self.pull(head={"sha": sha, "ref": BRANCH})
        self.run_id = 8
        return sha

    def asking(self, choice):
        """The second real failure, the Ask answered with `choice`: (exit, out, the Ask's body, origin's head while it waited)."""
        sha = self.after_one_fix()
        with self.asking_desk() as desk:
            proc = self.fail_twice(desk=desk)
            self.wait_for("the Ask", lambda: self.of(desk, "POST", "/api/asks") or proc.poll() is not None)
            asked = [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]
            self.assertEqual(len(asked), 1)
            self.wait_for("its answer to be asked for", lambda: self.of(desk, "GET", "/api/asks"))
            self.assertIsNone(proc.poll(), "the run did not wait")
            self.assertEqual(self.origin_head(), sha)
            self.assertEqual(self.board()["phases"][9]["status"], "blocked")
            self.fix("src/again.txt")
            self.assertEqual(self.push()[0], 2, "a push while it waits on a person")
            self.assertEqual(self.origin_head(), sha)
            desk.answer("GET", "/api/asks", 200, self.answered(choice, "answer"))
            code, out, err = self.finish(proc)
        return code, out + err, asked[0], sha

    def test_a_second_real_failure_asks_naming_the_job_and_waits(self):
        code, said, ask, sha = self.asking("fix-again")
        self.assertEqual((ask["kind"], ask["fingerprint"]), ("decide", "hold:9:1"))
        self.assertIn(PART, ask["question"])
        self.assertEqual([c["id"] for c in ask["choices"]], ["fix-again", "leave-it"])
        # One more, and only one: the job is the session's again, and the push takes one commit.
        self.assertEqual(code, 8, said)
        self.assertIn(PART, said)
        self.assertEqual(self.board()["phases"][9]["status"], "active")
        self.assertEqual(self.push()[0], 0)
        self.assertNotEqual(self.origin_head(), sha)
        # What goes up with the fix does not say the run is still held.
        there = json.loads(self.git("show", f"{BRANCH}:docs/boards/2026-09-13-scratch.json", cwd=self.origin))
        self.assertNotEqual(there["phases"][9]["status"], "blocked")

    def test_left_to_the_person_the_watch_is_over_and_phase_9_stays_open(self):
        code, said, _, sha = self.asking("leave-it")
        self.assertEqual(code, 10, said)
        self.assertEqual(self.board()["watch"]["state"], "over")
        self.assertEqual(self.board()["phases"][9]["status"], "active")
        self.assertEqual(self.github_now()["pull"]["labels"], [])
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), sha)

    def test_with_no_desk_to_ask_on_it_ends_4_and_pushes_nothing(self):
        sha = self.after_one_fix()
        code, out, err = self.finish(self.fail_twice())
        self.assertEqual(code, 4, out + err)
        self.assertIn(PART, out)
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), sha)

    def test_a_runner_s_watch_raises_the_question_and_leaves_the_wait_to_the_runner(self):
        self.after_one_fix()
        with self.asking_desk() as desk:
            code, out, err = self.finish(self.fail_twice("--runner", desk=desk))
            self.assertEqual(code, 13, out + err)
            self.assertEqual(self.board()["phases"][9]["status"], "blocked")
            hold = self.start_hold(self.env(desk), n="9")
            self.wait_for("the Ask", lambda: self.of(desk, "POST", "/api/asks"))
            desk.answer("GET", "/api/asks", 200, self.answered("fix-again", "Try one more fix"))
            code, out, err = self.finish(hold)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.board()["watch"]["state"], "handed")
        self.assertEqual(self.board()["watch"]["limit"], 2)


class Conflict(Handed):
    """S4. A pull request GitHub cannot merge is not finished."""

    def main_moves(self, name="src/shared.txt"):
        """main and the branch each change one file, on a real remote."""
        self.fix(name)
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.git("checkout", "-q", "-B", "elsewhere", "origin/main")
        self.write(name, "main's\n")
        self.write(".github/workflows/deploy.yml", "on: push\n")
        self.git("add", "-f", name, ".github")
        self.git("commit", "-q", "-m", "main moved")
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")
        self.git("checkout", "-q", BRANCH)
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH}, mergeable=False, mergeable_state="dirty")
        self.github(runs=[self.green()])

    def test_main_is_brought_in_and_the_files_that_conflict_are_named(self):
        self.main_moves()
        before = self.origin_head()
        code, out, err = self.watch()
        self.assertEqual(code, 9, out + err)
        self.assertTrue(any("src/shared.txt" in note for note in self.notes()), self.notes())
        self.assertIn("src/shared.txt", out)
        self.assertRegex(self.git("status", "--porcelain"), r"(?m)^(UU|AA) src/shared\.txt$")
        self.assertEqual(self.board()["watch"]["handed"]["files"], ["src/shared.txt"])
        # Not resolved: nothing goes up, and it is told what is missing.
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("the merge is not committed yet", err)
        self.assertEqual(self.origin_head(), before)
        # Resolved: the merge goes up, main's own workflow with it, and it is not one of the fixes.
        self.write("src/shared.txt", "both\n")
        self.git("add", "src/shared.txt")
        self.git("commit", "-q", "--no-edit")
        code, out, err = self.push()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.board()["watch"]["fixes"], 0)

    def test_a_commit_that_does_not_merge_main_is_refused(self):
        self.main_moves()
        before = self.origin_head()
        self.assertEqual(self.watch()[0], 9)
        self.git("merge", "--abort")
        self.fix("src/other.txt")
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("does not merge main", err)
        self.assertEqual(self.origin_head(), before)

    def test_a_workflow_changed_inside_the_merge_is_refused(self):
        self.main_moves()
        before = self.origin_head()
        self.assertEqual(self.watch()[0], 9)
        self.write("src/shared.txt", "both\n")
        self.write(".github/workflows/deploy.yml", "on: never\n")
        self.git("add", "src/shared.txt", ".github")
        self.git("commit", "-q", "--no-edit")
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), before)

    def test_work_not_committed_is_not_merged_over(self):
        self.main_moves()
        self.write("src/shared.txt", "half done\n")
        code, out, err = self.watch()
        self.assertEqual(code, 9, out + err)
        self.assertIn("not committed", out)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, ".git", "MERGE_HEAD")))
        with open(os.path.join(self.tmp.name, "src/shared.txt")) as f:
            self.assertEqual(f.read(), "half done\n")


class Closing(WatchHarness):
    """S4. Phase 9 closes on what GitHub says, not on what the run says."""

    def close(self, **more):
        return self.pipeline("phase", "scratch", "9", "done", **more)

    def watched(self):
        self.edit_board(lambda run: run.update(watch={"pr": PR, "state": "over"}))

    def test_green_with_a_conflict_stays_open(self):
        self.watched()
        self.github(runs=[self.green()])
        self.pull(mergeable=False, mergeable_state="dirty")
        code, out, err = self.close()
        self.assertEqual(code, 2, out)
        self.assertIn("conflict", err)
        self.assertEqual(self.board()["phases"][9]["status"], "active")

    def test_pending_red_and_unread_stay_open(self):
        self.watched()
        for name, change in {"pending": {"runs": [self.running()]}, "red": {"runs": [self.red()]}, "unread": {"noActions": True}}.items():
            with self.subTest(name):
                self.github(**change)
                self.assertEqual(self.close()[0], 2)
                self.assertEqual(self.board()["phases"][9]["status"], "active")

    def test_green_and_mergeable_closes_and_so_does_a_merged_one(self):
        self.watched()
        self.github(runs=[self.green()])
        self.assertEqual(self.close()[0], 0)
        self.edit_board(self.at_finish)
        self.pull(state="closed", merged=True)
        self.assertEqual(self.close()[0], 0)

    def test_a_desk_started_run_does_not_close_past_a_pull_request_it_never_watched(self):
        self.github(runs=[self.green()])
        code, _, err = self.close(ALYDASH_RUN_START="start-1")
        self.assertEqual(code, 2)
        self.assertIn("watch-pr", err)


class SmallerDesks(WatchHarness):
    """S7. Gate 7 runs the repository's smaller desks, where it has them, on the commit it proves."""

    LINE = "Smaller desks (pnpm desks:smaller at {sha}): {told}\n"

    def setUp(self):
        super().setUp()

        def at_gate_7(run):
            for p in run["phases"]:
                p.update(status="active" if p["n"] == 7 else "done" if p["n"] < 7 else "pending", steps=[])
            run["phases"][7].update(plain="The goal is shown.", started="2026-12-27T09:00:00.000Z")
        self.edit_board(at_gate_7)
        self.has_desks("desks:smaller")

    def has_desks(self, script):
        self.commit_file("package.json", json.dumps({"scripts": {script: "tsx desks.ts"}}))
        self.sha = self.git("rev-parse", "HEAD")

    def commit_file(self, path, text):
        full = os.path.join(self.tmp.name, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", path)

    def close(self, line, sha=None):
        os.makedirs(os.path.join(self.root, "measurements"), exist_ok=True)
        with open(os.path.join(self.root, "measurements", "2026-09-13-scratch-evidence.md"), "w") as f:
            f.write("# Evidence\n\nNo runnable surface. No browser suite.\n\n" + line.format(sha=(sha or self.sha)[:12], told="{told}"))
        code, _, err = self.pipeline("phase", "scratch", "7", "done")
        return code, err

    def told(self, words):
        return self.LINE.replace("{told}", words)

    def test_an_evidence_doc_without_their_totals_is_refused(self):
        code, err = self.close("")
        self.assertEqual(code, 2)
        self.assertIn("pnpm desks:smaller", err)

    def test_a_failure_a_part_of_them_and_a_commit_nobody_has_are_refused(self):
        for name, line, sha, why in (("failed", self.told("6 passed, 1 failed"), None, "1 failed"),
                                     ("only", self.told("1 passed, 0 failed (only github)"), None, "only"),
                                     ("none", self.told("0 passed, 0 failed"), None, "0 passed"),
                                     ("commit", self.told("7 passed, 0 failed"), "0123456789ab", "0123456789ab")):
            with self.subTest(name):
                code, err = self.close(line, sha)
                self.assertEqual(code, 2)
                self.assertIn("smaller desks", err)
                self.assertIn(why, err)

    def test_code_written_after_they_ran_is_refused_and_the_runs_own_documents_are_not(self):
        self.commit_file(os.path.relpath(os.path.join(self.root, "measurements", "more.md"), self.tmp.name), "more\n")
        self.commit_file("src/late.ts", "late\n")
        code, err = self.close(self.told("7 passed, 0 failed"))
        self.assertEqual(code, 2)
        self.assertIn("src/late.ts", err)
        self.assertNotIn("more.md", err)

    def test_their_totals_close_it_and_so_does_a_repository_with_none(self):
        self.commit_file(os.path.relpath(os.path.join(self.root, "measurements", "more.md"), self.tmp.name), "more\n")
        code, err = self.close(self.told("7 passed, 0 failed"))
        self.assertEqual(code, 0, err)

    def test_a_repository_without_them_is_asked_nothing(self):
        self.has_desks("test")
        code, err = self.close("")
        self.assertEqual(code, 0, err)


class ReviewedStates(Handed):
    """Gate 8. What GitHub says that the first rule misread, each through the command."""

    def ends(self, proc, seconds=4):
        """The exit code, or None when it is still waiting after a while."""
        try:
            return proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return None

    def close(self, **more):
        return self.pipeline("phase", "scratch", "9", "done", **more)

    def test_a_check_classic_protection_requires_is_required(self):
        self.github(required=[], classic=[TESTS, "vercel"], runs=[self.green()])
        self.assertIsNone(self.ends(self.start_watch(), 3), "vercel has not passed")
        self.assertEqual(self.close()[0], 2)
        self.github(classic=[TESTS])
        self.assertEqual(self.watch()[0], 0)

    def test_unstable_with_nothing_required_and_no_actions_is_not_passed(self):
        self.github(required=[], noActions=True)
        self.pull(mergeable_state="unstable")
        self.assertEqual(self.watch()[0], 12)
        self.assertEqual(self.close()[0], 2)
        self.github(required=[TESTS])
        self.assertEqual(self.watch()[0], 0, "what is required has passed when GitHub says unstable")

    def test_a_draft_is_waited_on_and_phase_9_says_so(self):
        self.github(runs=[self.green()])
        self.pull(draft=True, mergeable_state="draft")
        self.assertIsNone(self.ends(self.start_watch(), 3))
        code, _, err = self.close()
        self.assertEqual(code, 2)
        self.assertIn("it is a draft", err)

    def test_rules_that_may_not_be_read_are_none_required_and_a_rate_limit_is_not_that(self):
        self.github(noRules="Upgrade to GitHub Pro or make this repository public to enable this feature.", runs=[self.green()])
        self.pull(mergeable_state="clean")
        self.assertEqual(self.watch()[0], 0)
        self.github(noRules="API rate limit exceeded for installation ID 1.")
        self.assertIsNone(self.ends(self.start_watch(PIPELINE_WATCH_INTERVAL="2"), 3))
        # Rules nobody could read, and GitHub says something stands in the way: not passed.
        self.github(noRules="Resource not accessible by integration")
        self.pull(mergeable_state="blocked")
        self.assertIsNone(self.ends(self.start_watch(), 3))

    def test_a_mistyped_number_changes_nothing_on_the_ledger(self):
        self.handed_a_failure()
        self.github(other=dict(self.github_now()["pull"], number=14, state="closed", merged=True, head={"sha": "0" * 40, "ref": "other"}))
        before = self.board()["watch"]
        out = subprocess.run([sys.executable, PIPELINE, "--root", self.root, "watch-pr", "scratch", "--pr", "14"], capture_output=True, text=True,
                             cwd=self.tmp.name, env=self.env())
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("so it is not watched", out.stderr)
        self.assertEqual(self.board()["watch"], before)
        self.assertEqual(self.close()[0], 2)

    def test_a_pull_request_open_from_another_branch_is_not_watched(self):
        self.pull(head={"sha": self.origin_head(), "ref": "someone-elses"})
        self.assertEqual(self.watch()[0], 2)
        self.assertNotIn("watch", self.board())
        self.assertEqual(self.github_now()["pull"]["labels"], [])

    def test_a_watch_killed_before_its_first_look_opens_when_started_again(self):
        self.github(down=True)
        proc = self.start_watch()
        self.wait_for("a try", lambda: self.passes() >= 1)
        proc.kill()
        proc.wait()
        self.github(down=False)
        proc = self.start_watch()
        self.wait_for("the label", lambda: self.github_now()["pull"]["labels"])
        self.wait_for("the ledger's word of it", lambda: (self.board().get("watch") or {}).get("labelled"))
        # And one killed once it was on the ledger, before the label.
        proc.kill()
        proc.wait()
        self.edit_board(lambda run: run["watch"].pop("labelled"))
        self.pull(labels=[])
        proc = self.start_watch()
        self.wait_for("the label again", lambda: self.github_now()["pull"]["labels"])

    def test_github_out_of_reach_for_good_ends_12(self):
        self.github(down=True)
        code, out, err = self.watch(PIPELINE_WATCH_INTERVAL="0.02")
        self.assertEqual(code, 12, out + err)

    def test_the_newest_run_of_a_workflow_is_the_one_read(self):
        old = dict(self.red(), workflow_id=1)
        new = dict(self.green(), workflow_id=1, id=8)
        self.github(runs=[old, new])
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.calls("rerun-failed-jobs"), [])

    def test_the_same_job_of_two_runs_is_two_jobs(self):
        def ci(run_id, event, conclusion):
            return dict(workflow(run_id, "CI", [job(run_id * 10, TESTS, conclusion, LOG)], conclusion=conclusion), workflow_id=1, event=event)
        self.github(required=[TESTS], runs=[ci(7, "push", "failure"), ci(8, "pull_request", None)])
        proc = self.start_watch()
        self.wait_for("the first re-run", lambda: self.calls("runs/7/rerun-failed-jobs"))
        self.after_a_pass(proc)
        self.github(runs=[self.github_now()["runs"][0], ci(8, "pull_request", "failure")])
        self.wait_for("the other's own re-run", lambda: self.calls("runs/8/rerun-failed-jobs") or proc.poll() is not None)
        self.assertIsNone(proc.poll(), "one failure of each is not two of one")

    def two_attempts(self, *attempts):
        """Jobs A and B, attempt by attempt: the exit code after the last, or None while it waits."""
        def ci(at, a, b):
            return workflow(7, "CI", [job(71, "A", a, LOG), job(72, "B", b, "")], at, "failure")
        self.github(required=["A", "B"], runs=[ci(1, *attempts[0])])
        proc = self.start_watch()
        for at, said in enumerate(attempts[1:], 2):
            self.wait_for("a re-run", lambda at=at: len(self.calls("rerun-failed-jobs")) == at - 1 or proc.poll() is not None)
            self.github(runs=[ci(at, *said)])
        return self.ends(proc)

    def test_a_cancelled_job_is_run_again_and_is_no_first_failure(self):
        self.assertIsNone(self.two_attempts(("failure", "cancelled"), ("success", "failure")))
        self.assertEqual(len(self.calls("rerun-failed-jobs")), 2, "B failed once, so it is run again")

    def test_a_job_cancelled_twice_counts(self):
        self.assertEqual(self.two_attempts(("success", "cancelled"), ("success", "cancelled")), 8)

    def test_a_job_past_the_first_hundred_is_read(self):
        self.github(required=[TESTS], runs=[workflow(7, "CI", [job(1000 + i, f"part {i}", "success") for i in range(100)] + [job(71, TESTS, "failure", LOG)],
                                                     conclusion="failure")])
        self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))

    def test_a_token_in_a_log_is_neither_printed_nor_kept(self):
        token = "gh" + "p_" + "a1B2" * 9
        log = f"Error: clone with {token} failed\nError: {'x' * 280} {token}\n"
        self.github(runs=[self.red(log=log)])
        proc = self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))
        self.github(runs=[self.red(attempt=2, log=log)])
        code, out, err = self.finish(proc)
        self.assertEqual(code, 8)
        self.assertIn("Error: clone with", out)
        for said in (out, err, json.dumps(self.board()), self.events_text()):
            self.assertNotIn(token[:12], said)

    def test_five_jobs_lines_are_kept_and_every_name(self):
        def many(attempt):
            return workflow(7, "CI", [job(70 + i, f"part {i}", "failure", LOG) for i in range(8)], attempt, "failure")
        self.github(required=["part 0"], runs=[many(1)])
        proc = self.start_watch()
        self.wait_for("the re-run", lambda: self.calls("rerun-failed-jobs"))
        self.github(runs=[many(2)])
        code, out, _ = self.finish(proc)
        self.assertEqual(code, 8)
        jobs = self.board()["watch"]["handed"]["jobs"]
        self.assertEqual((len(jobs), sum(1 for one in jobs if one["lines"])), (8, 5))
        self.assertTrue(all(f"part {i}" in out for i in range(8)))

    def test_a_watch_opened_again_has_a_new_time_limit(self):
        self.assertEqual(self.watch("--hours", "0.0001")[0], 11)
        self.assertIsNone(self.ends(self.start_watch("--hours", "6"), 3))

    def test_a_stop_from_the_desk_takes_the_label_off(self):
        with Listener() as desk:
            proc = self.start_watch(desk=desk)
            self.wait_for("the label", lambda: self.github_now()["pull"]["labels"])
            self.after_a_pass(proc)
            desk.server.reply = {"session": {"id": "s1"}, "directive": {"kind": "stop"}}
            code, out, err = self.finish(proc)
        self.assertEqual(code, 3, out + err)
        self.assertEqual(self.github_now()["pull"]["labels"], [])
        self.assertEqual((self.board()["watch"]["state"], self.board()["watch"]["outcome"]), ("over", "stopped"))

    def test_work_the_pull_request_lacks_keeps_phase_9_open(self):
        self.github(runs=[self.green()])
        self.assertEqual(self.watch()[0], 0)
        start = self.git("rev-parse", "HEAD")
        self.fix("src/late.txt")
        code, _, err = self.close()
        self.assertEqual(code, 2)
        self.assertIn("commits here are not on the pull request: push them and watch again", err)
        self.undo(start)
        self.git("add", "docs/boards")
        self.git("commit", "-q", "-m", "chore: board")
        self.assertEqual(self.close()[0], 0, "the board's own commits are not work")

    def test_a_merged_pull_request_closes_whatever_is_here(self):
        self.pull(state="closed", merged=True)
        self.assertEqual(self.watch()[0], 0)
        self.fix("src/late.txt")
        self.assertEqual(self.close()[0], 0)


class ReviewedPush(Handed):
    """Gate 8. The push, what follows it, and the question past the limit."""

    main_moves = Conflict.main_moves
    after_one_fix = TheLimit.after_one_fix

    def main_moves_again(self):
        there = os.path.join(self.gh_dir, "there")
        self.git("clone", "-q", "-b", "main", self.origin, there)
        with open(os.path.join(there, "unrelated.txt"), "w") as f:
            f.write("x\n")
        os.makedirs(os.path.join(there, ".github", "workflows"), exist_ok=True)
        with open(os.path.join(there, ".github", "workflows", "deploy.yml"), "w") as f:
            f.write("on: [push, pull_request]\n")
        self.git("add", ".", cwd=there)
        self.git("commit", "-q", "-m", "main moved again", cwd=there)
        self.git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=there)

    def resolved(self):
        self.main_moves()
        self.assertEqual(self.watch()[0], 9)
        self.write("src/shared.txt", "both\n")
        self.git("add", "src/shared.txt")
        self.git("commit", "-q", "--no-edit")

    def test_a_merge_of_the_main_that_was_handed_over_goes_up_though_main_moved_on(self):
        self.resolved()
        self.main_moves_again()
        code, out, err = self.push()
        self.assertEqual(code, 0, out + err)
        # GitHub has the merge and still says it conflicts, with a main it does not hold: said again.
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH})
        self.assertEqual(self.watch()[0], 9)

    def test_two_merges_of_main_go_up_and_a_plain_commit_among_them_does_not(self):
        self.resolved()
        self.main_moves_again()
        self.git("fetch", "-q", "origin")
        self.git("merge", "-q", "--no-edit", "origin/main")
        before = self.origin_head()
        self.fix("src/extra.txt")
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), before)
        self.git("reset", "-q", "--soft", "HEAD^")
        self.git("reset", "-q", "--", "src/extra.txt")
        code, out, err = self.push()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))

    def test_a_merge_of_something_else_is_not_a_merge_of_main(self):
        self.main_moves()
        self.assertEqual(self.watch()[0], 9)
        self.git("merge", "--abort")
        tip = self.git("rev-parse", "HEAD")
        self.fix("src/side.txt")
        side = self.git("rev-parse", "HEAD")
        self.undo(tip)
        self.git("merge", "-q", "--no-ff", "--no-edit", side)
        self.assertEqual(self.push()[0], 2)

    def test_a_merge_of_something_else_beside_the_merge_of_main_is_refused(self):
        self.resolved()
        merged, before = self.git("rev-parse", "HEAD"), self.origin_head()
        self.fix("src/side.txt")
        side = self.git("rev-parse", "HEAD")
        self.undo(merged)
        self.git("merge", "-q", "--no-ff", "--no-edit", side)
        self.assertEqual(self.push()[0], 2)
        self.assertEqual(self.origin_head(), before)

    def test_a_fix_is_no_merge(self):
        self.handed_a_failure()
        tip = self.git("rev-parse", "HEAD")
        self.fix("src/side.txt")
        side = self.git("rev-parse", "HEAD")
        self.undo(tip)
        self.git("merge", "-q", "--no-ff", "--no-edit", side)
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("this one is a merge", err)
        self.assertEqual(self.origin_head(), tip)

    def test_the_head_that_was_handed_over_is_waited_past_after_a_push(self):
        self.handed_a_failure()
        sha = self.fix()
        self.assertEqual(self.push()[0], 0)
        proc = self.start_watch()
        self.after_a_pass(proc)
        self.assertIsNone(proc.poll(), "GitHub still shows the old head, and its old failure")
        self.pull(head={"sha": sha, "ref": BRANCH})
        self.github(runs=[self.green()])
        self.assertEqual(self.finish(proc)[0], 0)

    def test_a_conflict_the_head_already_answers_is_github_s_old_word(self):
        self.resolved()
        self.assertEqual(self.push()[0], 0)
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH})
        proc = self.start_watch()
        self.after_a_pass(proc)
        self.assertIsNone(proc.poll())
        self.pull(mergeable=True, mergeable_state="clean")
        self.assertEqual(self.finish(proc)[0], 0)

    def test_a_merge_made_here_and_not_pushed_is_said_to_be_that(self):
        self.resolved()
        self.edit_board(lambda run: run["watch"].update(state="watching", handed=None))
        code, out, err = self.watch()
        self.assertEqual(code, 9, out + err)
        self.assertIn("not pushed", out)
        self.assertEqual(self.push()[0], 0)

    def slow_fetch(self, *args):
        real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
        slow = os.path.join(self.gh_dir, "bin", "git")
        with open(slow, "w") as f:
            f.write(f'#!/bin/sh\nfor a in "$@"; do [ "$a" = fetch ] && exec sleep 5; done\nexec {real} "$@"\n')
        os.chmod(slow, 0o755)
        code = "import sys, pipeline; pipeline.PUSH_TIMEOUT_S = 0.3; pipeline.WATCH_UNREAD_MAX = 2; sys.argv = ['pipeline.py'] + sys.argv[1:]; pipeline.main()"
        out = subprocess.run([sys.executable, "-c", code, "--root", self.root, "watch-pr", "scratch", *args], capture_output=True, text=True,
                             cwd=self.tmp.name, env=self.env(PYTHONPATH=HERE), timeout=60)
        os.remove(slow)
        return out

    def test_a_fetch_that_takes_too_long_is_no_crash(self):
        self.main_moves()
        out = self.slow_fetch("--pr", str(PR))
        self.assertEqual(out.returncode, 12, out.stderr)
        self.assertNotIn("Traceback", out.stderr)
        self.assertEqual(self.watch()[0], 9)
        self.write("src/shared.txt", "both\n")
        self.git("add", "src/shared.txt")
        self.git("commit", "-q", "--no-edit")
        out = self.slow_fetch("--push")
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("nothing was pushed", out.stderr)

    def test_a_hook_script_without_an_extension_is_one_too(self):
        self.write("lefthook.yml", "pre-push:\n  commands:\n    a:\n      run: sh scripts/check\n")
        self.write("scripts/check", "exit 0\n")
        self.git("add", "lefthook.yml", "scripts/check")
        self.git("commit", "-q", "-m", "hooks")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.pull(head={"sha": self.origin_head(), "ref": BRANCH})
        self.handed_a_failure()
        self.fix("scripts/check")
        code, _, err = self.push()
        self.assertEqual(code, 2)
        self.assertIn("scripts/check", err)

    # ---------- the question past the limit ----------

    def test_one_more_records_the_answer_given_in_chat(self):
        said = "yes, once more"
        self.assertEqual(self.pipeline("watch-pr", "scratch", "--one-more", said)[0], 2, "nothing was asked yet")
        self.after_one_fix()
        self.assertEqual(self.finish(self.fail_twice())[0], 4)
        self.fix("src/again.txt")
        self.assertEqual(self.push()[0], 2)
        code, _, err = self.pipeline("watch-pr", "scratch", "--one-more", said, ALYDASH_RUN_START="start-1")
        self.assertEqual(code, 2, "nobody is at the keyboard of a desk-started run")
        self.assertEqual(self.pipeline("watch-pr", "scratch", "--one-more", " ")[0], 2)
        code, out, err = self.pipeline("watch-pr", "scratch", "--one-more", said)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(any(said in note for note in self.notes("decision")))
        self.assertEqual(self.push()[0], 0)
        self.assertEqual(self.pipeline("watch-pr", "scratch", "--one-more", said)[0], 2, "one answer, one fix")

    def test_the_time_a_question_waits_is_not_the_watch_s(self):
        for runner in (False, True):
            with self.subTest(runner=runner):
                if runner:
                    self.edit_board(lambda run: run.pop("watch"))
                    self.edit_board(self.at_finish)
                    self.github(runs=[self.running()])
                    self.run_id = 7
                self.after_one_fix() if not runner else self.edit_board(lambda run: run.update(watch={"pr": PR, "opened": "x", "state": "pushed", "labelled": False,
                                                                                                       "deadline": time.time() + 600, "fixes": 1, "limit": 1}))
                with self.asking_desk() as desk:
                    proc = self.fail_twice(*(["--runner"] if runner else []), desk=desk)
                    if runner:
                        self.assertEqual(self.finish(proc)[0], 13)
                    self.wait_for("the question", lambda: (self.board()["watch"].get("asked")))
                    # An hour ago, as far as the ledger knows.
                    before = self.board()["watch"]["deadline"]
                    self.wait_for("the Ask on the ledger", lambda: runner or self.of(desk, "GET", "/api/asks"))
                    self.edit_board(lambda run: run["watch"].update(asked=time.time() - 3600))
                    desk.answer("GET", "/api/asks", 200, self.answered("fix-again", "Try one more fix"))
                    self.finish(self.start_hold(self.env(desk), n="9") if runner else proc)
                watch = self.board()["watch"]
                self.assertAlmostEqual(watch["deadline"] - before, 3600, delta=30)
                self.assertIsNone(watch.get("asked"))


class TheMachinesToken(unittest.TestCase):
    """Gate 8. On a machine each `gh` call asks the desk for a token, 60 an hour
    at most: the watch asks once and hands it to every call."""

    TOKEN = "gh" + "s_" + "k1Te" * 9

    def setUp(self):
        import pipeline
        self.pipeline = pipeline
        self.asked, self.seen, self.argv, self.refusing = 0, [], [], set()
        self.fails = False

        def run(command, **options):
            self.argv.append(command)
            answer = lambda code, out, err="": subprocess.CompletedProcess(command, code, out, err)  # noqa: E731
            if command[1:3] == ["auth", "token"]:
                self.asked += 1
                # As the machine's `gh` does: a token it is handed is the one it prints.
                if options["env"].get("GH_TOKEN"):
                    return answer(0, options["env"]["GH_TOKEN"] + "\n")
                return answer(1, "", "no desk") if self.fails else answer(0, f"{self.TOKEN}{self.asked}\n")
            token = options["env"].get("GH_TOKEN")
            self.seen.append(token)
            if token in self.refusing:
                return answer(1, "", "gh: Bad credentials (HTTP 401)")
            path = command[2]
            if "/pulls/" in path:
                return answer(0, json.dumps({"state": "open", "mergeable": True, "mergeable_state": "blocked", "head": {"sha": "a1", "ref": "b"}, "base": {"ref": "main"}}))
            return answer(0, "[]" if "rules/" in path else "{}")
        self.clock = 1000.0
        for target, name, value in ((pipeline.subprocess, "run", run), (pipeline, "repo_root", lambda: "."), (pipeline.time, "monotonic", lambda: self.clock)):
            patch = unittest.mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start("start-1")
        pipeline._gh_token = None
        self.addCleanup(setattr, pipeline, "_gh_token", None)

    def start(self, value):
        patch = unittest.mock.patch.dict(os.environ, {"ALYDASH_RUN_START": value})
        patch.start()
        os.environ.pop("GH_TOKEN", None)
        self.addCleanup(patch.stop)

    def test_a_hundred_looks_ask_once(self):
        for _ in range(100):
            self.pipeline.snapshot(41)
        self.assertEqual(self.asked, 1)
        self.assertGreaterEqual(len(self.seen), 400)
        self.assertEqual(set(self.seen), {f"{self.TOKEN}1"})
        self.assertFalse(any(self.TOKEN in word for command in self.argv for word in command), "a token on a command line")
        self.assertNotIn("GH_TOKEN", os.environ)

    def test_it_is_asked_again_after_45_minutes_and_once_after_a_401(self):
        self.pipeline.gh("api", "x")
        self.clock += 44 * 60
        self.pipeline.gh("api", "x")
        self.assertEqual(self.asked, 1)
        self.clock += 2 * 60
        self.pipeline.gh("api", "x")
        self.assertEqual(self.asked, 2)
        self.refusing = {f"{self.TOKEN}2"}
        self.pipeline.gh("api", "x")
        self.assertEqual((self.asked, self.seen[-1]), (3, f"{self.TOKEN}3"))
        self.refusing = {f"{self.TOKEN}{n}" for n in range(9)}
        with self.assertRaises(self.pipeline.GitHubUnread):
            self.pipeline.gh("api", "x")
        self.assertEqual(self.asked, 4)

    def test_a_token_an_error_repeats_is_not_said(self):
        """One of no known shape, so only its own value gives it away."""
        self.TOKEN = "opaque-" + "q7" * 9
        inner = self.pipeline.subprocess.run

        def run(command, **options):
            if command[1:3] == ["auth", "token"]:
                return inner(command, **options)
            return subprocess.CompletedProcess(command, 1, "", f"gh: could not use {options['env']['GH_TOKEN']} here (HTTP 500)")
        with unittest.mock.patch.object(self.pipeline.subprocess, "run", run):
            with self.assertRaises(self.pipeline.GitHubUnread) as raised:
                self.pipeline.gh("api", "x")
        self.assertNotIn(self.TOKEN, str(raised.exception))
        self.assertIn("could not use", str(raised.exception))

    def test_a_token_already_in_the_environment_is_not_the_answer(self):
        """The session's own, an hour old: asked for with it, the machine's `gh` would hand it back."""
        os.environ["GH_TOKEN"] = old = self.TOKEN + "old"
        self.refusing = {old}
        self.pipeline.gh("api", "x")
        self.clock += 46 * 60
        self.pipeline.gh("api", "x")
        self.refusing.add(f"{self.TOKEN}2")
        self.pipeline.gh("api", "x")
        self.assertEqual(self.asked, 3)
        self.assertEqual([one[-1] for one in self.seen], ["1", "2", "2", "3"])

    def test_with_no_token_to_be_had_it_goes_on_as_before(self):
        self.fails = True
        for _ in range(20):
            self.pipeline.gh("api", "x")
        self.assertEqual((self.asked, set(self.seen)), (1, {None}))

    def test_a_run_at_a_keyboard_asks_for_none(self):
        self.start("")
        self.pipeline.gh("api", "x")
        self.assertEqual((self.asked, self.seen), (0, [None]))


class Rules(unittest.TestCase):
    """The rule by itself, no process and no GitHub."""

    SNAP = {"merged": False, "open": True, "head": "a1", "labels": [], "mergeable": True, "state": "clean", "strict": False, "required": [TESTS], "quiet_s": 0,
            "runs": [{"id": 7, "workflow": "Deploy", "attempt": 1, "over": True, "conclusion": "success", "jobs": [{"id": 71, "name": TESTS, "conclusion": "success"}]}]}

    def test_behind_is_a_conflict_only_where_the_branch_must_be_up_to_date(self):
        self.assertEqual(watch_rules.look(dict(self.SNAP, state="behind", strict=True), {})["act"], "conflict")
        self.assertEqual(watch_rules.look(dict(self.SNAP, state="behind"), {})["act"], "passed")

    def test_a_head_with_no_runs_yet_is_given_time_for_them(self):
        none = dict(self.SNAP, required=[], runs=[])
        self.assertEqual(watch_rules.look(none, {})["act"], "wait")
        self.assertEqual(watch_rules.look(dict(none, quiet_s=watch_rules.NO_RUNS_S), {})["act"], "passed")

    def test_two_processes_saving_a_ledger_never_share_a_file(self):
        """Each writes a file of its own and moves it in: with one name between them, a ledger was left half one and half the other."""
        import pipeline
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "run.json")
            pipeline.save(path, {"pad": ["x" * 50] * 2000})
            code = "import sys, pipeline\nfor i in range(150): pipeline.write_watch(sys.argv[1], **{sys.argv[2]: i})"
            both = [subprocess.Popen([sys.executable, "-c", code, path, name], cwd=HERE, stderr=subprocess.PIPE, text=True) for name in "ab"]
            said = [one.communicate(timeout=60)[1] for one in both]
            self.assertEqual([one.returncode for one in both], [0, 0], said)
            self.assertEqual(len(pipeline.load(path)["pad"]), 2000)
            self.assertEqual(os.listdir(folder), ["run.json"])

    def test_no_gh_call_that_merges_is_ever_made(self):
        for args in (["pr", "merge", "41"], ["pr", "merge", "41", "--auto"], ["-R", "a/b", "pr", "merge", "41"], ["pr", "-R", "a/b", "merge", "41"],
                     ["pr", "--repo", "a/b", "merge", "41"], ["pr", "--repo=a/b", "merge"], ["pr", "-Ra/b", "merge"],
                     ["api", "-X", "PATCH", "repos/a/b/git/refs/heads/main", "-f", "sha=1"], ["api", "repos/a/b/git/refs/heads/main", "-f", "sha=1"],
                     ["api", "-XPATCH", "/repos/a/b/git/refs/heads/main"], ["api", "--method=DELETE", "repos/a/b/git/refs/heads/x"],
                     ["api", "--method", "PUT", "repos/a/b/pulls/41/merge"], ["api", "-X", "POST", "repos/a/b/merges"],
                     ["api", "graphql", "-f", "query=mutation { mergePullRequest(input: {}) { clientMutationId } }"],
                     ["api", "graphql", "-f", "query=mutation { enablePullRequestAutoMerge(input: {}) { clientMutationId } }"]):
            self.assertTrue(watch_rules.merges(args), args)
        for args in (["pr", "view", "41"], ["api", "repos/a/b/pulls/41"], ["api", "repos/a/b/issues/41/labels"], ["pr", "create", "--title", "merge the lists"],
                     ["pr", "-R", "a/b", "view", "merge"], ["api", "repos/a/b/git/refs/heads/main"], ["api", "-X", "GET", "repos/a/b/git/refs/heads/main"]):
            self.assertFalse(watch_rules.merges(args), args)

    def test_the_script_s_own_gh_refuses_a_merge_before_it_runs_one(self):
        with tempfile.TemporaryDirectory() as folder:
            ran = os.path.join(folder, "ran")
            with open(os.path.join(folder, "gh"), "w") as f:
                f.write(f"#!/bin/sh\ntouch '{ran}'\n")
            os.chmod(os.path.join(folder, "gh"), 0o755)
            out = subprocess.run([sys.executable, "-c", "import pipeline; pipeline.gh('pr', 'merge', '41', '--squash')"], capture_output=True, text=True,
                                 cwd=os.path.dirname(os.path.abspath(__file__)), env=dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"]))
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn("never merges", out.stderr)
            self.assertFalse(os.path.exists(ran))

    def test_a_re_run_already_asked_for_is_waited_on(self):
        """GitHub may still show the first attempt at the next look: the job is not run again for it."""
        snap = {"merged": False, "open": True, "head": "a1", "labels": [], "mergeable": True, "state": "blocked", "strict": False, "required": [TESTS],
                "quiet_s": 0, "runs": [{"id": 7, "workflow": "Deploy", "attempt": 1, "over": True, "conclusion": "failure", "jobs": [{"id": 71, "name": TESTS, "conclusion": "failure"}]}]}
        first = watch_rules.look(snap, {})
        self.assertEqual((first["act"], [one["at"] for one in first["jobs"]]), ("rerun", ["7/1"]))
        kept = {"reruns": ["7/1"], "failed": {"a1": {first["jobs"][0]["key"]: {"name": TESTS, "at": ["7/1"]}}}}
        self.assertEqual(watch_rules.look(snap, kept)["act"], "wait")

    def test_a_log_s_failing_lines_and_specs(self):
        lines, specs = watch_rules.failing(LOG)
        self.assertEqual(specs, ["e2e/run-page.spec.ts"])
        self.assertIn("Error: expect(locator).toBeVisible() failed", lines)
        self.assertFalse(any("4 passed" in line for line in lines))
        self.assertFalse(any(line.startswith("2026-") for line in lines))


if __name__ == "__main__":
    unittest.main()
