#!/usr/bin/env python3
"""`pipeline.py item`, Phase 0's item file and `evidence` by ordinal, tested
against a fake desk.

ALYDAS-1080, S3. A run on a machine has no desk MCP tools, so it reads its
item with its own credential: `item <slug> [--item KEY] [--write]` reads
`GET /api/work/criteria?item=KEY` (the criteria, with their row ids and
ordinals) and `GET /api/work/item?item=KEY` (the item's description, its
Context included), and `--write` keeps them in `specs/<date>-<slug>-item.md`,
which Phase 0 asks for on a run with a desk credential and an item. A criteria
read refused or unreached still leaves that file with `--write`, saying the
item could not be read and why, with an escalated line on the run's page, and
exits 2. Gate 7's
evidence plan may name a criterion by `ordinal`; `evidence` resolves it to
the row id in a temporary copy handed to the poster.

Every test runs pipeline.py as a subprocess in a scratch git repository whose
origin no real credential is filed under, against the recording listener
test_heartbeat.py uses, so no test can reach a real desk.

  python3 -m unittest test_item -v

Python 3.9+, stdlib only.
"""
import datetime as dt
import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest

from test_heartbeat import (PIPELINE, PROXY_VARIABLES, RUN_START_VARIABLE, RUN_VARIABLES, TOKEN_VARIABLE,
                            URL_VARIABLE, WORK_ITEM_VARIABLE, Listener, closed_port)

CREDENTIALS_VARIABLE = "ALYDASH_CREDENTIALS"
SECRET = "it3m-s3cr3t-never-printed"
SLUG = "machine-desk"
KEY = "ALYDAS-1080"
ORIGIN = "https://github.com/example-owner/example-repo.git"
REPO = "example-owner/example-repo"
CRITERIA = "/api/work/criteria"
ITEM = "/api/work/item"
HEARTBEAT = "/api/sessions/heartbeat"
CONTEXT_LINE = "- Shell is Tauri (Rust)."
DESCRIPTION = ("As the owner, I want a Mac app that opens and signs in.\n\n## Context\n\n"
               + CONTEXT_LINE + "\n- Sign in with Claude is identity only.")
ROWS = [
    {"id": "c-one", "ordinal": 1, "text": "The script reads the criteria", "met": False},
    {"id": "c-two", "ordinal": 2, "text": "A laptop run does the same", "met": True},
    {"id": "c-four", "ordinal": 4, "text": "A refused read names read:WorkItem", "met": False},
]
GRANT_REFUSED = "You cannot read work items."
NOT_HERE = "That work item is not here, or this token does not speak for its app."


def iso(days):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def criteria_answer(rows=ROWS):
    return {"criteria": rows, "steps": []}


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", self.repo, "remote", "add", "origin", ORIGIN], check=True)
        self.root = os.path.join(self.repo, "docs")
        self.store = os.path.join(self.tmp.name, "credentials.json")
        out = self.run_pipeline("init", SLUG, "--title", "Machine desk", "--goal", "A machine run reads its item.")
        self.assertEqual(out.returncode, 0, out.stderr)

    def run_pipeline(self, *args, env=None):
        environment = dict(os.environ)
        for name in (URL_VARIABLE, TOKEN_VARIABLE, CREDENTIALS_VARIABLE, WORK_ITEM_VARIABLE, "CLAUDE_PLUGIN_DATA",
                     "CLAUDE_CODE_SESSION_ID") + RUN_VARIABLES + PROXY_VARIABLES:
            environment.pop(name, None)
        environment.update(env or {})
        out = subprocess.run([sys.executable, PIPELINE, "--root", self.root] + list(args),
                             capture_output=True, text=True, cwd=self.repo, env=environment, timeout=120)
        self.assertNotIn(SECRET, out.stdout + out.stderr, "the token was printed")
        return out

    def desk(self, criteria=(200, None), item=(200, None)):
        listener = Listener(status=500, reply={"error": "not a route this command uses"})
        listener.answer("GET", CRITERIA, criteria[0], criteria[1] if criteria[1] is not None else criteria_answer())
        listener.answer("GET", ITEM, item[0], item[1] if item[1] is not None else
                        {"key": KEY, "title": "A machine run uses the desk", "kind": "feature", "description": DESCRIPTION})
        listener.answer("POST", HEARTBEAT, 200, {"session": {"id": "s1"}})
        return listener

    def exported(self, desk, **more):
        return dict({URL_VARIABLE: desk.url, TOKEN_VARIABLE: SECRET, WORK_ITEM_VARIABLE: KEY}, **more)

    def write_store(self, desk, **extra):
        with open(self.store, "w") as handle:
            json.dump({"entries": [dict({"desk": desk.url, "appId": "app_1", "appName": "alydash", "repo": REPO,
                                         "token": SECRET, "expiresAt": iso(30)}, **extra)]}, handle)
        return {CREDENTIALS_VARIABLE: self.store, WORK_ITEM_VARIABLE: KEY}

    def item_files(self):
        return sorted(glob.glob(os.path.join(self.root, "specs", f"*{SLUG}*item.md")))

    def events(self):
        found = glob.glob(os.path.join(self.root, "boards", f"*-{SLUG}.events.jsonl"))
        with open(found[0]) as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def escalated(self):
        return [e for e in self.events() if e.get("event") == "escalated"]

    def refusal_file(self):
        files = self.item_files()
        self.assertEqual(len(files), 1, files)
        with open(files[0], encoding="utf-8") as handle:
            return files[0], handle.read()

    def reads(self, desk):
        return [(r["method"], r["path"]) for r in desk.requests if r["path"] != HEARTBEAT]


class ItemCase(Harness):
    def test_it_prints_each_criterion_with_its_row_id_and_ordinal_then_the_description(self):
        with self.desk() as desk:
            out = self.run_pipeline("item", SLUG, env=self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [("GET", f"{CRITERIA}?item={KEY}"), ("GET", f"{ITEM}?item={KEY}")])
        for request in desk.requests:
            self.assertEqual(request["headers"].get("authorization"), "bearer " + SECRET)
        lines = out.stdout.splitlines()
        self.assertIn("c-one  1  open  The script reads the criteria", lines)
        self.assertIn("c-two  2  met  A laptop run does the same", lines)
        self.assertIn("c-four  4  open  A refused read names read:WorkItem", lines)
        self.assertIn(CONTEXT_LINE, lines, "the description's Context is printed line by line")
        self.assertLess(lines.index("c-four  4  open  A refused read names read:WorkItem"), lines.index(CONTEXT_LINE))
        self.assertEqual(self.item_files(), [], "without --write nothing is written")

    def test_write_keeps_the_description_word_for_word_and_the_criteria_by_number(self):
        with self.desk() as desk:
            out = self.run_pipeline("item", SLUG, "--write", env=self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        files = self.item_files()
        self.assertEqual(len(files), 1, files)
        self.assertRegex(os.path.basename(files[0]), rf"^\d{{4}}-\d{{2}}-\d{{2}}-{SLUG}-item\.md$")
        with open(files[0], encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text, f"# {KEY}, as the desk has it\n\n{DESCRIPTION}\n\n## Criteria\n\n"
                               "1. The script reads the criteria (id c-one)\n"
                               "2. A laptop run does the same (id c-two)\n"
                               "4. A refused read names read:WorkItem (id c-four)\n")
        self.assertIn(files[0], out.stdout)

    def test_item_names_the_key_over_the_runs_own(self):
        with self.desk() as desk:
            out = self.run_pipeline("item", SLUG, "--item", "ALYDAS-7", env=self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [("GET", f"{CRITERIA}?item=ALYDAS-7"), ("GET", f"{ITEM}?item=ALYDAS-7")])

    def test_a_run_with_no_item_is_told_to_name_one(self):
        with self.desk() as desk:
            env = self.exported(desk)
            env.pop(WORK_ITEM_VARIABLE)
            out = self.run_pipeline("item", SLUG, env=env)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("--item", out.stderr)
        self.assertEqual(self.reads(desk), [])

    def test_a_laptop_run_reads_with_the_stored_credential(self):
        """Criterion 3: no MCP server and no exported token, the plugin's store alone."""
        with self.desk() as desk:
            out = self.run_pipeline("item", SLUG, "--write", env=self.write_store(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [("GET", f"{CRITERIA}?item={KEY}"), ("GET", f"{ITEM}?item={KEY}")])
        self.assertEqual({r["headers"].get("authorization") for r in desk.requests}, {"bearer " + SECRET})
        self.assertEqual(len(self.item_files()), 1)

    def test_no_credential_exits_4_and_reads_nothing(self):
        with self.desk() as desk:
            out = self.run_pipeline("item", SLUG, env={URL_VARIABLE: desk.url, WORK_ITEM_VARIABLE: KEY})
        self.assertEqual(out.returncode, 4, out.stdout + out.stderr)
        self.assertEqual(desk.requests, [])
        self.assertIn("no desk", out.stderr)

    def test_a_refused_criteria_read_without_write_writes_and_logs_nothing(self):
        with self.desk(criteria=(403, {"error": GRANT_REFUSED})) as desk:
            out = self.run_pipeline("item", SLUG, env=self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(f"403 {GRANT_REFUSED}", out.stderr)
        self.assertIn("nothing was written", out.stderr)
        self.assertEqual(self.item_files(), [])
        self.assertEqual(self.escalated(), [])

    def test_a_refused_item_read_exits_2(self):
        with self.desk(item=(403, {"error": GRANT_REFUSED})) as desk:
            out = self.run_pipeline("item", SLUG, "--write", env=self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(f"403 {GRANT_REFUSED}", out.stderr)
        self.assertEqual(self.item_files(), [])

    def test_an_older_desk_without_the_item_route_still_gives_the_criteria(self):
        for status, said in ((404, NOT_HERE), (401, "Sign in to do this.")):
            with self.subTest(status=status):
                for found in self.item_files():
                    os.remove(found)
                with self.desk(item=(status, {"error": said})) as desk:
                    out = self.run_pipeline("item", SLUG, "--write", env=self.exported(desk))
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("c-one  1  open  The script reads the criteria", out.stdout)
                self.assertIn("the description could not be read on this desk", out.stdout)
                with open(self.item_files()[0], encoding="utf-8") as handle:
                    text = handle.read()
                self.assertIn("the description could not be read on this desk", text)
                self.assertIn("1. The script reads the criteria (id c-one)", text)

    def test_a_desk_that_quotes_the_token_back_does_not_get_it_printed_or_written(self):
        with self.desk(item=(200, {"key": KEY, "title": "t", "kind": "feature",
                                   "description": f"token {SECRET} here"})) as desk:
            out = self.run_pipeline("item", SLUG, "--write", env=self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        with open(self.item_files()[0], encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn(SECRET, text)
        self.assertIn("token <token> here", text)

    def test_an_answer_of_another_shape_is_a_sentence_not_a_traceback(self):
        with self.desk(criteria=(200, {"criteria": "no"})) as desk:
            out = self.run_pipeline("item", SLUG, env=self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_a_guessed_key_the_desk_does_not_have_is_forgotten(self):
        """A key guessed from the slug that the desk has no item for is
        dropped, as the beat drops it, so Phase 0 does not ask for its file."""
        out = self.run_pipeline("init", "wave-3-fix", "--title", "W", "--goal", "g")
        self.assertEqual(out.returncode, 0, out.stderr)
        with self.desk(criteria=(404, {"error": NOT_HERE})) as desk:
            env = self.exported(desk)
            env.pop(WORK_ITEM_VARIABLE)
            out = self.run_pipeline("item", "wave-3-fix", "--write", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertIn("WAVE-3", out.stderr)
            self.assertEqual(self.reads(desk), [("GET", f"{CRITERIA}?item=WAVE-3")])
            ledger = glob.glob(os.path.join(self.root, "boards", "*-wave-3-fix.json"))[0]
            with open(ledger) as handle:
                self.assertEqual(json.load(handle).get("item_guess_refused"), ["WAVE-3"])


    def test_a_named_key_the_desk_refuses_is_kept_and_leaves_a_refusal_file(self):
        """ALYDAS-1080, Gate 6 and Gate 8. A key a person named with
        ALYDASH_WORK_ITEM is not a guess: a 404 for it is a refusal, it is not
        forgotten, and `--write` leaves the item file saying it could not be
        read, so Phase 0 is not a dead end."""
        with self.desk(criteria=(404, {"error": NOT_HERE})) as desk:
            env = self.exported(desk)
            out = self.run_pipeline("item", SLUG, "--write", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertNotIn("no longer names it", out.stderr)
            ledger = glob.glob(os.path.join(self.root, "boards", f"*-{SLUG}.json"))[0]
            with open(ledger) as handle:
                self.assertFalse(json.load(handle).get("item_guess_refused"))
        _, text = self.refusal_file()
        self.assertIn(f"404 {NOT_HERE}", text)

    def test_a_desk_that_quotes_the_token_in_a_refusal_does_not_get_it_written(self):
        with self.desk(criteria=(403, {"error": f"No: {SECRET} cannot read work items."})) as desk:
            out = self.run_pipeline("item", SLUG, "--write", env=self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        _, text = self.refusal_file()
        self.assertIn("No: <token> cannot read work items.", text)
        for found in glob.glob(os.path.join(self.root, "**", "*"), recursive=True):
            if os.path.isfile(found):
                with open(found, encoding="utf-8", errors="replace") as handle:
                    self.assertNotIn(SECRET, handle.read(), found)

class PhaseZeroCase(Harness):
    def ready_to_close(self, env, slug=SLUG):
        os.makedirs(os.path.join(self.root, "specs"), exist_ok=True)
        with open(os.path.join(self.root, "specs", f"2026-12-24-{slug}-goal.md"), "w") as handle:
            handle.write("# Goal\n\nObserved by running it.\n")
        for args in (("phase", slug, "0", "start"), ("note", slug, "0", "--plain", "The run reads its item."),
                     *(("step", slug, "0", str(n), "done") for n in range(1, 5))):
            out = self.run_pipeline(*args, env=env)
            self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_run_with_a_credential_and_an_item_cannot_close_phase_0_without_the_item_file(self):
        with self.desk() as desk:
            env = self.exported(desk)
            self.ready_to_close(env)
            out = self.run_pipeline("phase", SLUG, "0", "done", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertIn(f"item {SLUG} --write", out.stderr)
            self.assertIn("item file", out.stderr)
            out = self.run_pipeline("item", SLUG, "--write", env=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            out = self.run_pipeline("phase", SLUG, "0", "done", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_another_runs_item_file_does_not_close_this_runs_phase_0(self):
        """Gate 8. Run `machine-desk`'s item file lies in run `desk`'s docs
        root: its name ends in `-desk-item.md`, and it is not `desk`'s. A
        root of its own, since `find_run` takes `desk` for `machine-desk`
        beside it (`*-desk.json`)."""
        self.root = os.path.join(self.repo, "other-docs")
        out = self.run_pipeline("init", "desk", "--title", "Desk", "--goal", "g")
        self.assertEqual(out.returncode, 0, out.stderr)
        os.makedirs(os.path.join(self.root, "specs"))
        with open(os.path.join(self.root, "specs", f"{dt.date.today().isoformat()}-{SLUG}-item.md"), "w") as handle:
            handle.write(f"# {KEY}, as the desk has it\n")
        with self.desk() as desk:
            env = self.exported(desk)
            self.ready_to_close(env, slug="desk")
            out = self.run_pipeline("phase", "desk", "0", "done", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertIn("item desk --write", out.stderr)
            out = self.run_pipeline("item", "desk", "--write", env=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            out = self.run_pipeline("phase", "desk", "0", "done", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_key_guessed_from_the_slug_is_asked_for_too(self):
        """Gate 8. With ALYDASH_WORK_ITEM unset, the run's item is the key its
        slug names (`wave-3-fix` names WAVE-3), and Phase 0 asks for its file
        as it does for a named one."""
        out = self.run_pipeline("init", "wave-3-fix", "--title", "W", "--goal", "g")
        self.assertEqual(out.returncode, 0, out.stderr)
        with self.desk() as desk:
            env = self.exported(desk)
            env.pop(WORK_ITEM_VARIABLE)
            self.ready_to_close(env, slug="wave-3-fix")
            out = self.run_pipeline("phase", "wave-3-fix", "0", "done", env=env)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertIn("item wave-3-fix --write", out.stderr)
            out = self.run_pipeline("item", "wave-3-fix", "--write", env=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn(("GET", f"{CRITERIA}?item=WAVE-3"), self.reads(desk))
            out = self.run_pipeline("phase", "wave-3-fix", "0", "done", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_refused_read_leaves_a_file_a_line_and_exit_2_and_phase_0_closes_without_force(self):
        """Gate 8. A criteria read refused or unreached leaves the item file
        saying so, an escalated line on the run's page, and exit 2; Phase 0
        then closes with no --force, which a desk-started run has nobody to
        give."""
        cases = {
            "403": ((403, {"error": GRANT_REFUSED}), f"403 {GRANT_REFUSED}"),
            "401": ((401, {"error": "Sign in to do this."}), "401 Sign in to do this."),
            "404 on a named key": ((404, {"error": NOT_HERE}), f"404 {NOT_HERE}"),
            "unreachable": (None, "could not be reached"),
        }
        for name, (criteria, said) in cases.items():
            for machine in (False, True):
                with self.subTest(name, on_a_machine=machine):
                    self.setUp()
                    with self.desk(criteria=criteria or (200, None)) as desk:
                        env = self.exported(desk)
                        if criteria is None:
                            env[URL_VARIABLE] = f"http://127.0.0.1:{closed_port()}"
                        if machine:
                            env[RUN_START_VARIABLE] = "start_1"
                        self.ready_to_close(env)
                        out = self.run_pipeline("item", SLUG, "--write", env=env)
                        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                        target, text = self.refusal_file()
                        self.assertIn(target, out.stdout + out.stderr)
                        self.assertIn(f"{KEY} could not be read", text)
                        self.assertIn(said, text)
                        self.assertIn("by hand", text)
                        self.assertIn("criteria", text)
                        self.assertIn("Context", text)
                        if name == "403":
                            self.assertIn("read:WorkItem", text)
                            self.assertIn("read:WorkItem", out.stderr)
                        lines = self.escalated()
                        self.assertEqual(len(lines), 1, lines)
                        self.assertIn(KEY, lines[0]["note"])
                        self.assertIn(target, lines[0]["note"])
                        if name == "403":
                            self.assertIn("read:WorkItem", lines[0]["note"])
                        if criteria is not None:
                            beats = [r for r in desk.requests if r["path"] == HEARTBEAT]
                            self.assertTrue(beats, "the line was not beaten to the run's page")
                        for said_it in (text, lines[0]["note"], out.stderr):
                            if machine:
                                self.assertNotIn("/alydash:connect", said_it)
                        out = self.run_pipeline("phase", SLUG, "0", "done", env=env)
                    self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_a_stored_credential_counts_as_much_as_the_variables(self):
        with self.desk() as desk:
            env = self.write_store(desk)
            self.ready_to_close(env)
            out = self.run_pipeline("phase", SLUG, "0", "done", env=env)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(f"item {SLUG} --write", out.stderr)

    def test_without_a_credential_nothing_changes(self):
        self.ready_to_close({WORK_ITEM_VARIABLE: KEY})
        out = self.run_pipeline("phase", SLUG, "0", "done", env={WORK_ITEM_VARIABLE: KEY})
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_without_an_item_nothing_changes(self):
        with self.desk() as desk:
            env = self.exported(desk)
            env.pop(WORK_ITEM_VARIABLE)
            self.ready_to_close(env)
            out = self.run_pipeline("phase", SLUG, "0", "done", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_force_goes_past_it(self):
        with self.desk() as desk:
            env = self.exported(desk)
            self.ready_to_close(env)
            out = self.run_pipeline("phase", SLUG, "0", "done", "--force", "the desk was down", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)


class EvidenceByOrdinalCase(Harness):
    """The poster is a package script that copies the plan it was handed."""

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.repo, "scripts"), exist_ok=True)
        open(os.path.join(self.repo, "scripts", "post-evidence.ts"), "w").close()
        self.got = os.path.join(self.tmp.name, "got.json")
        with open(os.path.join(self.repo, "record.py"), "w") as handle:
            handle.write("import shutil, sys\nhanded = sys.argv[sys.argv.index('--plan') + 1]\n"
                         "shutil.copy(handed, %r)\nopen(%r, 'w').write(handed)\n"
                         "print('attached 1 screenshot and ticked 2 criteria')\n" % (self.got, self.got + ".path"))
        with open(os.path.join(self.repo, "package.json"), "w") as handle:
            json.dump({"name": "scratch", "scripts": {"post-evidence": f"{sys.executable} record.py"}}, handle)

    def plan(self, criteria, **extra):
        body = dict({"item": KEY, "appId": "app_1", "run": SLUG, "label": "A machine run uses the desk",
                     "screenshots": ["shots/wide.png"], "criteria": criteria}, **extra)
        path = os.path.join(self.repo, "plan.json")
        with open(path, "w") as handle:
            json.dump(body, handle)
        with open(path, "rb") as handle:
            return path, handle.read()

    def evidence(self, path, env):
        # The copy goes to the temporary folder, which is this case's own.
        self.temp = os.path.join(self.tmp.name, "temp")
        os.makedirs(self.temp, exist_ok=True)
        return self.run_pipeline("evidence", SLUG, "--plan", path, env=dict(env, TMPDIR=self.temp))

    def posted(self):
        with open(self.got) as handle:
            return json.load(handle)

    def test_ordinals_resolve_to_row_ids_in_a_copy_and_the_plan_is_untouched(self):
        lines = [{"ordinal": 1, "shown": True, "evidence": ["shots/wide.png"]},
                 {"id": "c-kept", "text": "Named by id", "shown": True, "evidence": ["shots/wide.png"]},
                 {"ordinal": 4, "text": "My own words", "shown": False, "why": "nothing on screen"}]
        path, before = self.plan(lines)
        with self.desk() as desk:
            out = self.evidence(path, self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.reads(desk), [("GET", f"{CRITERIA}?item={KEY}")])
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before, "the person's plan was edited")
        posted = self.posted()["criteria"]
        self.assertEqual(posted[0], {"id": "c-one", "text": "The script reads the criteria", "shown": True,
                                     "evidence": ["shots/wide.png"]})
        self.assertEqual(posted[1], lines[1], "a line with an id is handed over as it was")
        self.assertEqual(posted[2], {"id": "c-four", "text": "My own words", "shown": False, "why": "nothing on screen"})
        self.assertEqual(self.posted()["screenshots"], ["shots/wide.png"], "paths stay as written, read from the cwd")
        landed = [e for e in self.events() if e.get("event") == "landed"]
        self.assertEqual(len(landed), 1, self.events())
        with open(self.got + ".path") as handle:
            self.assertEqual(os.path.realpath(os.path.dirname(handle.read())), os.path.realpath(self.temp),
                             "the poster was not handed a copy in the temporary folder")
        self.assertEqual([n for n in os.listdir(self.temp) if n.startswith("evidence-plan-")], [],
                         "the temporary copy was not removed")
        self.assertEqual(glob.glob(os.path.join(self.repo, "**", "evidence-plan-*"), recursive=True), [],
                         "the temporary copy was put in the repository")

    def test_a_laptop_run_resolves_with_the_stored_credential(self):
        path, _ = self.plan([{"ordinal": 2, "shown": True, "evidence": ["shots/wide.png"]}])
        with self.desk() as desk:
            out = self.evidence(path, self.write_store(desk))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.posted()["criteria"][0]["id"], "c-two")
        self.assertEqual({r["headers"].get("authorization") for r in desk.requests}, {"bearer " + SECRET})

    def test_a_plan_with_ids_alone_reads_nothing_and_is_handed_over_as_it_is(self):
        lines = [{"id": "c-kept", "text": "Named by id", "shown": True, "evidence": ["shots/wide.png"]}]
        path, before = self.plan(lines)
        with self.desk() as desk:
            out = self.evidence(path, self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.reads(desk), [])
        with open(self.got, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_a_token_without_read_work_item_says_so_in_the_could_not_post_line(self):
        path, _ = self.plan([{"ordinal": 1, "shown": True, "evidence": ["shots/wide.png"]}])
        with self.desk(criteria=(403, {"error": GRANT_REFUSED})) as desk:
            out = self.evidence(path, self.exported(desk))
            beats = [r for r in desk.requests if r["path"] == HEARTBEAT]
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse(os.path.exists(self.got), "the poster ran")
        said = "the run's token lacks read:WorkItem, so the criteria's row ids could not be read"
        self.assertIn(said, out.stderr)
        escalated = [e for e in self.events() if e.get("event") == "escalated"]
        self.assertEqual(len(escalated), 1, self.events())
        self.assertTrue(escalated[0]["note"].startswith("Gate 7 could not post its evidence to the board"))
        self.assertIn(said, escalated[0]["note"])
        self.assertEqual(escalated[0].get("evidence"), "refused", "Gate 7 can close over it")
        self.assertEqual(escalated[0]["phase"], 7)
        self.assertTrue(beats, "the line was not beaten to the run's page")

    def test_another_refusal_is_recorded_with_the_desks_sentence(self):
        path, _ = self.plan([{"ordinal": 1, "shown": True, "evidence": ["shots/wide.png"]}])
        with self.desk(criteria=(404, {"error": NOT_HERE})) as desk:
            out = self.evidence(path, self.exported(desk))
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse(os.path.exists(self.got))
        escalated = [e for e in self.events() if e.get("event") == "escalated"]
        self.assertIn(NOT_HERE, escalated[0]["note"])
        self.assertNotIn("read:WorkItem", escalated[0]["note"])

    def test_an_ordinal_the_item_lacks_is_refused_by_number_before_anything_posts(self):
        path, _ = self.plan([{"ordinal": 1, "shown": True, "evidence": ["shots/wide.png"]},
                             {"ordinal": 3, "shown": False, "why": "x"}])
        with self.desk() as desk:
            out = self.evidence(path, self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertFalse(os.path.exists(self.got), "the poster ran")
        self.assertIn("criterion 3", out.stderr)
        self.assertIn(KEY, out.stderr)

    def test_an_ordinal_that_is_not_a_whole_number_is_refused(self):
        for bad in ("1", 1.5, True, 0):
            with self.subTest(ordinal=bad):
                path, _ = self.plan([{"ordinal": bad, "shown": True, "evidence": ["shots/wide.png"]}])
                with self.desk() as desk:
                    out = self.evidence(path, self.exported(desk))
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertFalse(os.path.exists(self.got))
                self.assertIn("criteria[0]", out.stderr)


if __name__ == "__main__":
    unittest.main()
