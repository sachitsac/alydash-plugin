#!/usr/bin/env python3
"""`pipeline.py propose` and `pipeline.py proposal`, tested against a stub desk.

ALYDAS-1038. A run's screenshots go with its proposal through a command that
reads them from disk with the run's desk credential, so no image bytes pass
through a tool call. `propose <slug> --plan <file.json>` checks everything it
can before it sends anything, uploads each image, then raises the proposal
naming them; `proposal <slug> <ask-id>` reads it back with the same
credential, since the session's read_proposal reads only its own token's.

Every test runs pipeline.py as a subprocess in a scratch git repository whose
origin no real credential is filed under, against the recording listener
test_heartbeat.py uses, so no test can reach a real desk.

  python3 -m unittest test_propose -v

Python 3.9+, stdlib only.
"""
import base64
import datetime as dt
import itertools
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zlib

from test_heartbeat import (PIPELINE, PROXY_VARIABLES, RUN_START_VARIABLE, RUN_VARIABLES, TOKEN_VARIABLE,
                            URL_VARIABLE, WORK_ITEM_VARIABLE, Listener)

CREDENTIALS_VARIABLE = "ALYDASH_CREDENTIALS"
SECRET = "pr0p0se-s3cr3t-never-printed"
SLUG = "shots"
ORIGIN = "https://github.com/example-owner/example-repo.git"
REPO = "example-owner/example-repo"
IMAGES = "/api/work/proposal-images"
PROPOSALS = "/api/work/proposals"
HEARTBEAT = "/api/sessions/heartbeat"
PROPOSE_SCOPE = "propose:Proposal"
WALL = 2_000_000  # the desk's ATTACHMENT_MAX_BYTES (packages/modules/work/src/attachments.ts)


def png(width, height):
    """A real PNG of `width` x `height`, one grey, built with zlib."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + b"\x80" * (width * 3)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height, 9))
            + chunk(b"IEND", b""))


def iso(days):
    when = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def entry(desk, token=SECRET, days=30, **extra):
    return dict({"desk": desk, "appId": "app_1", "appName": "alydash", "repo": REPO,
                 "token": token, "expiresAt": iso(days)}, **extra)


class ProposeCase(unittest.TestCase):
    def setUp(self):
        # Every token a case sends; clean() looks for a piece of each.
        self.tokens = [SECRET]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", self.repo, "remote", "add", "origin", ORIGIN], check=True)
        self.root = os.path.join(self.repo, "docs")
        self.store = os.path.join(self.tmp.name, "credentials.json")
        # The plan sits in a folder of its own, so a path read against the
        # working directory names nothing.
        self.plans = os.path.join(self.repo, "measurements", "plan")
        os.makedirs(os.path.join(self.plans, "shots"))
        out = self.run_pipeline("init", SLUG, "--title", "Shots", "--goal", "Screenshots from disk.")
        self.assertEqual(out.returncode, 0, out.stderr)
        # The desk's id for this run, which is not the name a proposal gives
        # the run: the slug is (Gate 4 #22).
        ledger = self.ledger_path()
        with open(ledger) as handle:
            run = json.load(handle)
        run["desk_run_id"] = "desk-run-id-not-the-slug"
        with open(ledger, "w") as handle:
            json.dump(run, handle)
        self.wide = self.image("shots/wide.png", png(1440, 900))
        self.small = self.image("shots/small.png", png(4, 3))

    # ---------- the harness ----------

    def ledger_path(self):
        boards = os.path.join(self.root, "boards")
        return os.path.join(boards, [n for n in os.listdir(boards) if n.endswith(f"-{SLUG}.json")][0])

    def run_pipeline(self, *args, env=None):
        environment = dict(os.environ)
        for name in (URL_VARIABLE, TOKEN_VARIABLE, CREDENTIALS_VARIABLE, WORK_ITEM_VARIABLE,
                     "CLAUDE_CODE_SESSION_ID") + RUN_VARIABLES + PROXY_VARIABLES:
            environment.pop(name, None)
        environment.update(env or {})
        out = subprocess.run([sys.executable, PIPELINE, "--root", self.root] + list(args),
                             capture_output=True, text=True, cwd=self.repo, env=environment)
        self.clean(out)
        return out

    def image(self, relative, data):
        path = os.path.join(self.plans, relative)
        with open(path, "wb") as handle:
            handle.write(data)
        return relative

    def plan(self, images=None, **extra):
        body = {"title": "Screenshots from disk",
                "lines": [{"title": "Send screenshots by path", "kind": "feature",
                           "description": "A run sends its screenshots from disk.", "criteria": ["It does."]}]}
        if images is not None:
            body["prototype"] = {"link": "https://desk.example/runs/r1", "images": images}
        body.update(extra)
        path = os.path.join(self.plans, "plan.json")
        with open(path, "w") as handle:
            json.dump(body, handle)
        return path

    def two(self):
        return [{"path": self.wide, "caption": "Needs you, wide"}, {"path": self.small, "caption": "small"}]

    def desk(self, upload=(201, None), proposal=(201, {"recorded": True, "ask": "ask_1"}), read=None):
        """A listener answering the three routes the way the desk does: each
        upload a new id, in order, unless the test names another answer."""
        listener = Listener(status=500, reply={"error": "not a route this command uses"})
        ids = itertools.count(1)
        status, reply = upload
        listener.answer("POST", IMAGES, status, reply if reply is not None else (lambda path: {"image": f"img_{next(ids)}"}))
        listener.answer("POST", PROPOSALS, *proposal)
        listener.answer("GET", PROPOSALS, *(read or (200, {"proposal": {
            "ask": "ask_1", "state": "open",
            "lines": [{"index": 0, "state": "filed", "key": "ALYDAS-9"}, {"index": 1, "state": "open", "key": None}],
            "prototype": {"link": "https://desk.example/runs/r1", "images": [
                {"id": "img_1", "caption": "Needs you, wide", "mediaType": "image/png", "byteSize": 145919},
                {"id": "img_2", "caption": None, "mediaType": "image/png", "byteSize": 77}]}}})))
        return listener

    def exported(self, desk):
        return {URL_VARIABLE: desk.url, TOKEN_VARIABLE: SECRET}

    def propose(self, plan, env):
        return self.run_pipeline("propose", SLUG, "--plan", plan, env=env)

    def write_store(self, *entries):
        with open(self.store, "w") as handle:
            json.dump({"entries": list(entries)}, handle)

    def clean(self, out):
        """Criterion 4: no token and no image bytes in anything printed, by
        any command of any case (run_pipeline calls this every time).

        Gate 6 (K21, K22, K23): not the whole token alone, but any 16
        characters of it, so a prefix or a spelling a weak redaction leaves
        is seen; and not the first 64 base64 characters of a file alone, but
        any 64 from anywhere in it, and its first 32 bytes as hex."""
        said = out.stdout + out.stderr
        for token in self.tokens:
            for start in range(len(token) - 15):
                self.assertNotIn(token[start:start + 16], said, f"a piece of the token {token!r} was printed")
        runs = re.findall(r"[A-Za-z0-9+/=]{64,}", said)
        shots = os.path.join(self.plans, "shots")
        for name in sorted(os.listdir(shots)) if os.path.isdir(shots) else []:
            with open(os.path.join(shots, name), "rb") as handle:
                data = handle.read()
            encoded = base64.b64encode(data).decode()
            self.assertNotIn(encoded[:64], said, f"the bytes of {name} were printed")
            self.assertNotIn(data[:32].hex(), said, f"the bytes of {name} were printed as hex")
            for run in runs:
                for start in range(len(run) - 63):
                    self.assertNotIn(run[start:start + 64], encoded, f"64 base64 characters of {name} were printed")

    def refused(self, out, desk, *words):
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        # ALYDAS-1080, S3: a token refused for its scope beats that line to
        # the run's page, so the check is that no image or proposal went.
        self.assertEqual([r for r in desk.requests if r["path"] != HEARTBEAT], [],
                         "something was sent before every check passed")
        for word in words:
            self.assertIn(word, out.stderr)

    # ---------- S1: it uploads by path and raises the proposal ----------

    def test_two_images_go_up_in_order_then_the_proposal_names_them_by_id(self):
        with self.desk() as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([(r["method"], r["path"]) for r in desk.requests],
                         [("POST", IMAGES), ("POST", IMAGES), ("POST", PROPOSALS)],
                         "two uploads, then one proposal, and no heartbeat")
        for request in desk.requests:
            self.assertEqual(request["headers"].get("authorization"), "bearer " + SECRET)
        bodies = desk.bodies()
        for body, relative in zip(bodies[:2], (self.wide, self.small)):
            with open(os.path.join(self.plans, relative), "rb") as handle:
                self.assertEqual(body, {"data": base64.b64encode(handle.read()).decode()})
        proposal = bodies[2]
        self.assertEqual(proposal["prototype"], {"link": "https://desk.example/runs/r1", "images": [
            {"image": "img_1", "caption": "Needs you, wide"}, {"image": "img_2", "caption": "small"}]})
        self.assertEqual(proposal["title"], "Screenshots from disk")
        self.assertEqual(proposal["lines"][0]["criteria"], ["It does."])
        self.assertEqual(proposal["run"], SLUG, "the run is named by the slug it beats with, not the desk's id")
        self.assertEqual(out.stdout.splitlines(), [f"image img_1  {self.wide}", f"image img_2  {self.small}",
                                                   "proposal ask_1"])

    def test_a_plan_with_no_prototype_raises_the_proposal_alone(self):
        with self.desk() as desk:
            out = self.propose(self.plan(), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["path"] for r in desk.requests], [PROPOSALS])
        self.assertNotIn("prototype", desk.bodies()[0])
        self.assertEqual(out.stdout.strip(), "proposal ask_1")

    def test_a_prototype_of_null_is_sent_as_it_is(self):
        with self.desk() as desk:
            out = self.propose(self.plan(prototype=None), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["path"] for r in desk.requests], [PROPOSALS])
        self.assertIsNone(desk.bodies()[0]["prototype"])

    def test_the_run_kept_for_the_read_back_is_never_beaten_to_the_desk(self):
        """The ledger keeps which run each Ask was raised in; a beat after it
        carries the ledger, and must not carry that."""
        with self.desk() as desk:
            self.assertEqual(self.propose(self.plan(self.two(), run="another-run"), self.exported(desk)).returncode, 0)
            with open(self.ledger_path()) as handle:
                self.assertEqual(json.load(handle)["proposals"], {"ask_1": {"run": "another-run"}})
            desk.clear()
            desk.answer("POST", "/api/sessions/heartbeat", 200, {"session": {"id": "s1"}})
            out = self.run_pipeline("phase", SLUG, "0", "start", env=self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        beats = [r for r in desk.requests if r["path"] == "/api/sessions/heartbeat"]
        self.assertEqual(len(beats), 1, [r["path"] for r in desk.requests])
        self.assertNotIn("proposals", beats[0]["raw"])
        self.assertNotIn("another-run", beats[0]["raw"])

    def test_an_image_of_exactly_the_wall_is_sent(self):
        at_wall = self.image("shots/at-wall.png", b"\x89PNG\r\n\x1a\n" + b"\0" * (WALL - 8))
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": at_wall}]), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["path"] for r in desk.requests], [IMAGES, PROPOSALS])
        self.assertEqual(desk.bodies()[1]["prototype"]["images"], [{"image": "img_1"}])

    def test_a_plan_that_names_its_run_keeps_it(self):
        with self.desk() as desk:
            out = self.propose(self.plan(self.two(), run="another-run"), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(desk.bodies()[2]["run"], "another-run")

    def test_a_plan_that_names_no_run_on_purpose_keeps_that(self):
        with self.desk() as desk:
            out = self.propose(self.plan(self.two(), run=None), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIsNone(desk.bodies()[2]["run"])

    # ---------- S1: nothing is sent until every check passes ----------

    def test_a_seventh_image_is_refused(self):
        images = [{"path": self.image(f"shots/{n}.png", png(2, 2))} for n in range(7)]
        with self.desk() as desk:
            out = self.propose(self.plan(images), self.exported(desk))
        self.refused(out, desk, "7 images", "at most 6")

    def test_six_images_are_sent_and_a_seventh_is_not(self):
        """Gate 6 (K1, K2): the cap held from both sides, at the cap itself."""
        images = [{"path": self.image(f"shots/{n}.png", png(2, 2))} for n in range(6)]
        with self.desk() as desk:
            out = self.propose(self.plan(images), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["path"] for r in desk.requests], [IMAGES] * 6 + [PROPOSALS])
        self.assertEqual(desk.bodies()[6]["prototype"]["images"], [{"image": f"img_{n}"} for n in range(1, 7)])

    def test_a_file_over_the_wall_is_refused_by_name(self):
        big = self.image("shots/big.png", b"\x89PNG\r\n\x1a\n" + b"\0" * (WALL - 7))
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide}, {"path": big}]), self.exported(desk))
        self.refused(out, desk, big, "2,000,001 bytes", "2,000,000")

    def test_a_file_that_is_not_an_image_is_refused_by_name(self):
        text = self.image("shots/notes.png", b"these are words, not a picture")
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide}, {"path": text}]), self.exported(desk))
        self.refused(out, desk, text, "PNG, JPEG or WebP")

    def test_jpeg_and_webp_pass_the_local_check(self):
        jpeg = self.image("shots/a.jpg", b"\xff\xd8\xff\xe0" + b"\0" * 20)
        webp = self.image("shots/a.webp", b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 8)
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": jpeg}, {"path": webp}]), self.exported(desk))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["path"] for r in desk.requests], [IMAGES, IMAGES, PROPOSALS])

    def test_a_file_with_only_part_of_a_signature_is_refused_by_name(self):
        """Gate 6 (K3, K4, K5): the whole signature, not its first bytes."""
        for name, data in (("two JPEG bytes", b"\xff\xd8\x00\xe0" + b"\0" * 20),
                           ("RIFF that is not WebP", b"RIFF\x10\0\0\0WAVEfmt " + b"\0" * 8),
                           ("four PNG bytes", b"\x89PNG\x00\x00\x00\x00" + b"\0" * 20)):
            with self.subTest(name):
                broken = self.image("shots/broken.png", data)
                with self.desk() as desk:
                    out = self.propose(self.plan([{"path": self.wide}, {"path": broken}]), self.exported(desk))
                self.refused(out, desk, broken, "PNG, JPEG or WebP")

    def test_a_missing_file_is_refused_by_name(self):
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide}, {"path": "shots/gone.png"}]), self.exported(desk))
        self.refused(out, desk, "shots/gone.png", "no file")

    def test_a_path_is_read_against_the_plan_files_folder_not_the_working_directory(self):
        # The same name at the working directory is not the file meant.
        os.makedirs(os.path.join(self.repo, "shots"), exist_ok=True)
        with open(os.path.join(self.repo, "shots", "only-here.png"), "wb") as handle:
            handle.write(png(2, 2))
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": "shots/only-here.png"}]), self.exported(desk))
        self.refused(out, desk, "shots/only-here.png", "no file")

    def test_a_link_that_is_not_https_is_refused_before_any_upload(self):
        with self.desk() as desk:
            plan = self.plan(self.two())
            with open(plan) as handle:
                body = json.load(handle)
            body["prototype"]["link"] = "http://desk.example/runs/r1"
            with open(plan, "w") as handle:
                json.dump(body, handle)
            out = self.propose(plan, self.exported(desk))
        self.refused(out, desk, "https://")

    def test_a_link_that_is_not_an_https_address_with_a_host_is_refused_before_any_upload(self):
        """Gate 6 (K6, K7, K8): https and nothing else, with a host, as a string."""
        for link in ("https:desk.example/runs/r1", "https://:443/runs/r1", "https://user@/runs/r1", "ftp://desk.example/x", "javascript:alert(1)",
                     "file:///etc/hosts", 5, {"href": "https://desk.example"}):
            with self.subTest(link=link):
                with self.desk() as desk:
                    out = self.propose(self.plan(self.two(), prototype={"link": link, "images": self.two()}),
                                       self.exported(desk))
                self.refused(out, desk, "https://")

    def test_an_image_that_names_a_path_and_an_uploaded_id_is_refused(self):
        """Gate 6 (K9): the path alone; this command makes the id."""
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide, "image": "img_9"}]), self.exported(desk))
        self.refused(out, desk, "image 1", "path")

    def test_a_plan_of_the_wrong_shape_is_refused_in_a_sentence(self):
        """Gate 6 (K28): a sentence and exit 2, never a traceback."""
        for body, words in (([], "not a JSON object"),
                            ({"title": "x", "prototype": "x"}, "not { link, images }"),
                            ({"title": "x", "prototype": {"images": "x"}}, "images are not a list")):
            with self.subTest(body=body):
                path = os.path.join(self.plans, "plan.json")
                with open(path, "w") as handle:
                    json.dump(body, handle)
                with self.desk() as desk:
                    out = self.propose(path, self.exported(desk))
                self.refused(out, desk, words, "nothing was sent")
                self.assertNotIn("Traceback", out.stderr)

    def test_an_image_named_by_an_uploaded_id_is_refused(self):
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide}, {"image": "img_9", "caption": "x"}]),
                               self.exported(desk))
        self.refused(out, desk, "image 2", "path")

    def test_a_plan_that_is_not_json_is_refused_by_name(self):
        path = os.path.join(self.plans, "plan.json")
        with open(path, "w") as handle:
            handle.write("{ not json")
        with self.desk() as desk:
            out = self.propose(path, self.exported(desk))
        self.refused(out, desk, "plan.json")

    # ---------- S1: the credential ----------

    def test_no_credential_is_refused_with_connect(self):
        with self.desk() as desk:
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: desk.url})
        self.refused(out, desk, "/alydash:connect")

    def test_a_stored_entry_whose_scopes_lack_propose_is_refused_with_connect_again(self):
        with self.desk() as desk:
            self.write_store(entry(desk.url, scopes=["heartbeat:AgentSession", "raise:Ask", "read:WorkItem"]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
        self.refused(out, desk, "/alydash:connect again", PROPOSE_SCOPE)

    def test_a_stored_entry_with_no_scopes_is_not_refused_before_asking(self):
        with self.desk() as desk:
            self.write_store(entry(desk.url))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["headers"].get("authorization") for r in desk.requests], ["bearer " + SECRET] * 3)

    def test_a_stored_entry_with_the_scope_is_sent(self):
        with self.desk() as desk:
            self.write_store(entry(desk.url, scopes=["raise:Ask", PROPOSE_SCOPE]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(desk.requests), 3)

    def test_the_scopes_read_are_the_chosen_entrys(self):
        """The entry taken is the one that expires last; the other's scopes say nothing."""
        with self.desk() as desk:
            self.write_store(entry(desk.url, token="older", days=5, scopes=[PROPOSE_SCOPE]),
                             entry(desk.url, days=30, scopes=["raise:Ask"]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
            self.refused(out, desk, "/alydash:connect again")
            self.write_store(entry(desk.url, days=30, scopes=[PROPOSE_SCOPE]),
                             entry(desk.url, token="older", days=5, scopes=["raise:Ask"]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual({r["headers"].get("authorization") for r in desk.requests}, {"bearer " + SECRET})

    def test_scopes_that_are_not_a_list_of_words_are_unknown_and_sent(self):
        """Gate 6 (K10). The rule: `scopes` that is not a list of strings says
        nothing about the token, as for `sends_heartbeat`, so the desk judges it."""
        for scopes in ([1, None], [PROPOSE_SCOPE, 7], "raise:Ask", {"raise:Ask": True}):
            with self.subTest(scopes=scopes):
                with self.desk() as desk:
                    self.write_store(entry(desk.url, scopes=scopes))
                    out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual([r["path"] for r in desk.requests], [IMAGES, IMAGES, PROPOSALS])

    def test_the_scopes_read_are_the_pinned_desks_entrys(self):
        """Gate 6 (K11). With ALYDASH_URL exported and no token, the token is
        the pinned desk's entry, so the scopes are that entry's too, not those
        of another desk's entry that expires later. Both ways round."""
        other = "http://127.0.0.1:9"
        with self.desk() as desk:
            self.write_store(entry(desk.url, days=5, scopes=["raise:Ask"]),
                             entry(other, token="other-desks-token", days=30, scopes=[PROPOSE_SCOPE]))
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: desk.url, CREDENTIALS_VARIABLE: self.store})
            self.refused(out, desk, "/alydash:connect again", PROPOSE_SCOPE)
            self.write_store(entry(desk.url, days=5, scopes=[PROPOSE_SCOPE]),
                             entry(other, token="other-desks-token", days=30, scopes=["raise:Ask"]))
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: desk.url, CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["headers"].get("authorization") for r in desk.requests], ["bearer " + SECRET] * 3)

    def test_an_exported_token_is_not_refused_for_a_stored_entrys_scopes(self):
        with self.desk() as desk:
            self.write_store(entry(desk.url, token="stored-one", scopes=["raise:Ask"]))
            out = self.propose(self.plan(self.two()), dict(self.exported(desk), **{CREDENTIALS_VARIABLE: self.store}))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual({r["headers"].get("authorization") for r in desk.requests}, {"bearer " + SECRET})

    # ---------- S1: the desk refuses ----------

    def test_a_refused_upload_says_the_desks_sentence_and_sends_no_proposal(self):
        sentence = "This token may not propose items."
        with self.desk(upload=(403, {"error": sentence})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual([r["path"] for r in desk.requests if r["path"] != HEARTBEAT], [IMAGES],
                         "a proposal was sent after a refused upload")
        self.assertIn(sentence, out.stderr)
        self.assertIn(self.wide, out.stderr)
        self.assertIn("Propose items", out.stderr)
        self.assertIn("/alydash:connect again", out.stderr)

    def test_a_refusal_other_than_403_does_not_blame_the_scope(self):
        sentence = "That file is not a PNG, JPEG or WebP image."
        with self.desk(upload=(400, {"error": sentence})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2)
        self.assertIn(sentence, out.stderr)
        self.assertNotIn("/alydash:connect", out.stderr)

    def test_a_404_does_not_blame_the_scope(self):
        """Gate 6 (K18): the Propose-items hint is for 403 alone."""
        with self.desk(upload=(404, {"error": "There is no such route."})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
            self.assertEqual(out.returncode, 2)
            self.assertIn("There is no such route.", out.stderr)
            self.assertNotIn("Propose items", out.stderr)
            self.assertNotIn("/alydash:connect", out.stderr)
        with self.desk(read=(404, {"error": "There is no such Ask."})) as desk:
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 2)
        self.assertIn("There is no such Ask.", out.stderr)
        self.assertNotIn("Propose items", out.stderr)
        self.assertNotIn("/alydash:connect", out.stderr)

    def test_an_upload_answer_that_names_no_image_sends_no_proposal(self):
        """Gate 6 (K16)."""
        for reply in ({}, {"image": ""}, {"image": 5}):
            with self.subTest(reply=reply):
                with self.desk(upload=(201, reply)) as desk:
                    out = self.propose(self.plan(self.two()), self.exported(desk))
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertIn("names no image", out.stderr)
                self.assertEqual([r["path"] for r in desk.requests], [IMAGES])

    def test_a_proposal_answer_that_names_no_ask_is_refused_and_not_kept(self):
        """Gate 6 (K17)."""
        with self.desk(proposal=(201, {"recorded": True})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("names no Ask", out.stderr)
        with open(self.ledger_path()) as handle:
            self.assertNotIn("proposals", json.load(handle))

    def test_a_desk_address_the_token_may_not_go_to_is_refused_with_the_token_taken_out(self):
        """Gate 6 (K19). The refusal quotes the desk's host, which here holds the token."""
        token = "pr0p0se-h0st-t0ken-never-printed"
        self.tokens.append(token)
        with self.desk() as desk:
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: f"http://{token}.example",
                                                       TOKEN_VARIABLE: token})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual(desk.requests, [])
        self.assertIn("https", out.stderr)
        self.assertIn("<token>", out.stderr, f"the refusal did not quote the token, so this proves nothing: {out.stderr!r}")

    def test_a_request_that_fails_before_the_desk_has_the_token_taken_out_in_every_spelling(self):
        """Gate 6 (K20). A token holding a newline cannot go in a header:
        the failure quotes the header escaped, which is not the raw token."""
        token = "pr0p0se-n3wl1ne-t0ken\nnever-printed-0123"
        self.tokens.append(token)
        with self.desk() as desk:
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: desk.url, TOKEN_VARIABLE: token})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual(desk.requests, [])
        self.assertIn("did not reach the desk", out.stderr)
        self.assertIn("<token>", out.stderr, f"the failure did not quote the token, so this proves nothing: {out.stderr!r}")

    def test_a_desk_that_cannot_be_reached_says_so(self):
        """The network-error branch with nothing listening."""
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        out = self.propose(self.plan(self.two()), {URL_VARIABLE: f"http://127.0.0.1:{port}", TOKEN_VARIABLE: SECRET})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("did not reach the desk", out.stderr)
        self.assertIn("no proposal was sent", out.stderr)

    def test_a_desk_that_quotes_the_token_back_escaped_does_not_get_it_printed(self):
        """Gate 6 (K21): the desk quotes the token as repr spells it, with
        its backslash doubled, which a replacement of the raw token misses."""
        token = "pr0p0se-b4cksl4sh\\t0ken-never-printed"
        self.tokens.append(token)
        with self.desk(upload=(403, {"error": f"bad bearer {repr(token)[1:-1]}"})) as desk:
            out = self.propose(self.plan(self.two()), {URL_VARIABLE: desk.url, TOKEN_VARIABLE: token})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual([r["headers"].get("authorization") for r in desk.requests if r["path"] != HEARTBEAT],
                         ["bearer " + token])
        self.assertIn("bad bearer <token>", out.stderr)
        # ALYDAS-1080, S3: the 403 is put on the run's page too, redacted there as well.
        with open(self.events_file()) as handle:
            page = handle.read()
        self.assertIn("bad bearer <token>", page)
        for start in range(len(token) - 15):
            self.assertNotIn(token[start:start + 16], page)

    def test_a_refused_proposal_says_the_desks_sentence(self):
        sentence = "That run has not reported here, so a proposal cannot be raised in it."
        with self.desk(proposal=(404, {"error": sentence})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2)
        self.assertEqual([r["path"] for r in desk.requests], [IMAGES, IMAGES, PROPOSALS])
        self.assertIn(sentence, out.stderr)

    def test_a_desk_that_quotes_the_token_back_does_not_get_it_printed(self):
        with self.desk(upload=(403, {"error": f"bad bearer {SECRET}"})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2)
        self.assertIn("bad bearer", out.stderr)

    # ---------- S2: it reads the proposal back ----------

    def read_back(self, desk, ask="ask_1", env=None):
        return self.run_pipeline("proposal", SLUG, ask, env=env or self.exported(desk))

    def reads(self, desk):
        return [urllib.parse.parse_qs(urllib.parse.urlsplit(r["path"]).query, keep_blank_values=True)
                for r in desk.requests if r["method"] == "GET"]

    def test_the_proposal_is_read_back_with_its_state_lines_and_images(self):
        with self.desk() as desk:
            self.assertEqual(self.propose(self.plan(self.two()), self.exported(desk)).returncode, 0)
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [{"ask": ["ask_1"], "run": [SLUG]}])
        self.assertEqual(desk.requests[-1]["headers"].get("authorization"), "bearer " + SECRET)
        self.assertEqual(out.stdout.splitlines(), [
            "proposal ask_1  open",
            "line 1  filed  ALYDAS-9",
            "line 2  open  -",
            "image img_1  145919 bytes  Needs you, wide",
            "image img_2  77 bytes",
        ])

    def test_the_read_back_names_the_run_the_plan_named(self):
        with self.desk() as desk:
            self.assertEqual(self.propose(self.plan(self.two(), run="another-run"), self.exported(desk)).returncode, 0)
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [{"ask": ["ask_1"], "run": ["another-run"]}])

    def test_the_read_back_of_a_proposal_raised_in_no_run_names_none(self):
        with self.desk() as desk:
            self.assertEqual(self.propose(self.plan(self.two(), run=None), self.exported(desk)).returncode, 0)
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [{"ask": ["ask_1"]}])

    def test_each_ask_keeps_its_own_run_and_is_read_back_in_it(self):
        """Gate 6 (K13, K14): a second proposal does not overwrite the first,
        and a read-back names the run of the Ask it reads."""
        with self.desk() as desk:
            self.assertEqual(self.propose(self.plan(self.two(), run="another-run"), self.exported(desk)).returncode, 0)
            desk.answer("POST", PROPOSALS, 201, {"recorded": True, "ask": "ask_2"})
            self.assertEqual(self.propose(self.plan(self.two()), self.exported(desk)).returncode, 0)
            with open(self.ledger_path()) as handle:
                self.assertEqual(json.load(handle)["proposals"],
                                 {"ask_1": {"run": "another-run"}, "ask_2": {"run": SLUG}})
            desk.clear()
            self.assertEqual(self.read_back(desk, ask="ask_2").returncode, 0)
            self.assertEqual(self.read_back(desk, ask="ask_1").returncode, 0)
        self.assertEqual(self.reads(desk), [{"ask": ["ask_2"], "run": [SLUG]}, {"ask": ["ask_1"], "run": ["another-run"]}])

    def test_the_read_back_is_one_get_and_its_ask_is_quoted(self):
        """K15 and K27: one GET and nothing else (no beat), and an Ask id
        holding & and # reaches the desk as itself."""
        odd = "ask&run=x#y"
        with self.desk() as desk:
            out = self.read_back(desk, ask=odd)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([r["method"] for r in desk.requests], ["GET"])
        self.assertEqual(self.reads(desk), [{"ask": [odd], "run": [SLUG]}])

    def test_a_proposal_this_ledger_never_raised_is_read_in_the_run(self):
        with self.desk() as desk:
            out = self.read_back(desk, ask="ask_elsewhere")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.reads(desk), [{"ask": ["ask_elsewhere"], "run": [SLUG]}])

    def test_a_refused_read_back_says_the_desks_sentence(self):
        sentence = f"There is no such Ask. {SECRET}"
        with self.desk(read=(404, {"error": sentence})) as desk:
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 2)
        self.assertIn("There is no such Ask.", out.stderr)

    def test_a_read_back_with_no_credential_is_refused_with_connect(self):
        with self.desk() as desk:
            out = self.read_back(desk, env={URL_VARIABLE: desk.url})
        self.refused(out, desk, "/alydash:connect")

    # ---------- Gate 8 fix pass ----------

    NOT_REPORTED = "That run has not reported here, so a proposal cannot be raised in it."

    def test_a_credential_that_does_not_beat_raises_the_proposal_in_no_run(self):
        """Gate 8 (R1, W2). A stored entry with no heartbeat scope is a desk
        without runs, so this run never reported there: the slug is not sent,
        the ledger keeps no run and the read-back names none. The same entry
        with the heartbeat scope still names the run by its slug."""
        with self.desk() as desk:
            self.write_store(entry(desk.url, scopes=["raise:Ask", PROPOSE_SCOPE]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("run", desk.bodies()[2])
            self.assertIsNone(desk.bodies()[2]["run"], "a run that never reported was named")
            with open(self.ledger_path()) as handle:
                self.assertEqual(json.load(handle)["proposals"], {"ask_1": {"run": None}})
            desk.clear()
            out = self.read_back(desk, env={CREDENTIALS_VARIABLE: self.store})
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(self.reads(desk), [{"ask": ["ask_1"]}])
        with self.desk() as desk:
            self.write_store(entry(desk.url, scopes=["heartbeat:AgentSession", "raise:Ask", PROPOSE_SCOPE]))
            out = self.propose(self.plan(self.two()), {CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(desk.bodies()[2]["run"], SLUG)

    def test_a_credential_that_does_not_beat_keeps_a_run_the_plan_names(self):
        with self.desk() as desk:
            self.write_store(entry(desk.url, scopes=["raise:Ask", PROPOSE_SCOPE]))
            out = self.propose(self.plan(self.two(), run="another-run"), {CREDENTIALS_VARIABLE: self.store})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(desk.bodies()[2]["run"], "another-run")

    def test_a_404_for_the_named_run_says_it_has_not_reported_and_to_send_run_null(self):
        """Gate 8 (R1, W2): the refusal names the way out."""
        with self.desk(proposal=(404, {"error": self.NOT_REPORTED})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(self.NOT_REPORTED, out.stderr)
        self.assertIn("has not reported to this desk", out.stderr)
        self.assertIn('"run": null', out.stderr)

    def test_no_other_404_says_to_send_run_null(self):
        """Gate 8: the hint is for the proposal of a named run alone, not for
        an upload, a read-back, or a proposal already raised in no run."""
        cases = (("upload", dict(upload=(404, {"error": "There is no such route."})), {}),
                 # The desk checks the run first, so a later 404 on the
                 # proposal (an item, a repository) is about a run that did report.
                 ("proposal, an item", dict(proposal=(404, {"error": "That work item is not here, or this token "
                                                                      "does not speak for its app."})), {}),
                 ("proposal in no run", dict(proposal=(404, {"error": self.NOT_REPORTED})), {"run": None}))
        for name, answers, extra in cases:
            with self.subTest(name):
                with self.desk(**answers) as desk:
                    out = self.propose(self.plan(self.two(), **extra), self.exported(desk))
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertNotIn('"run": null', out.stderr)
                self.assertNotIn("has not reported to this desk", out.stderr)
        with self.desk(read=(404, {"error": "There is no such Ask."})) as desk:
            out = self.read_back(desk)
        self.assertEqual(out.returncode, 2)
        self.assertNotIn('"run": null', out.stderr)

    def test_a_duplicate_names_the_ask_already_raised_and_how_to_read_it(self):
        """Gate 8 (W1). The desk answers a duplicate 409 with `{error, ask}`."""
        sentence = "This token already has that proposal waiting for an answer."
        with self.desk(proposal=(409, {"error": sentence, "ask": "ask_9"})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(sentence, out.stderr)
        self.assertIn("already raised as Ask ask_9", out.stderr)
        self.assertIn(f"`proposal {SLUG} ask_9`", out.stderr)

    def test_a_409_without_an_ask_says_only_the_desks_sentence(self):
        with self.desk(proposal=(409, {"error": "Something else clashed."})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("Something else clashed.", out.stderr)
        self.assertNotIn("already raised", out.stderr)

    # ---------- ALYDAS-1080, S3: a token without the scope says so on the run's page ----------

    def escalated(self):
        found = [n for n in os.listdir(os.path.join(self.root, "boards")) if n.endswith(f"-{SLUG}.events.jsonl")][0]
        with open(os.path.join(self.root, "boards", found)) as handle:
            return [e for e in (json.loads(line) for line in handle if line.strip()) if e.get("event") == "escalated"]

    def beats(self, desk):
        return [r for r in desk.requests if r["path"] == HEARTBEAT]

    def scope_refused(self, out, desk, on_a_machine):
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        lines = self.escalated()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(PROPOSE_SCOPE, lines[0]["note"])
        self.assertIn("plan.json", lines[0]["note"], "the line says where the plan file was left")
        self.assertIn(PROPOSE_SCOPE, out.stderr)
        for said in (lines[0]["note"], out.stderr):
            if on_a_machine:
                self.assertNotIn("/alydash:connect", said)
            else:
                self.assertIn("/alydash:connect again", said)
        self.assertTrue(os.path.isfile(os.path.join(self.plans, "plan.json")), "the plan file was not left in place")
        self.assertTrue(self.beats(desk), "the line was not beaten to the run's page")

    def test_a_stored_entry_without_the_scope_logs_it_on_the_runs_page(self):
        for machine in (False, True):
            with self.subTest(on_a_machine=machine):
                with self.desk() as desk:
                    desk.answer("POST", HEARTBEAT, 200, {"session": {"id": "s1"}})
                    self.write_store(entry(desk.url, scopes=["heartbeat:AgentSession", "raise:Ask", "read:WorkItem"]))
                    env = {CREDENTIALS_VARIABLE: self.store}
                    if machine:
                        env[RUN_START_VARIABLE] = "start_1"
                    out = self.propose(self.plan(self.two()), env)
                    self.scope_refused(out, desk, machine)
                    self.assertIn("lacks Propose items", self.escalated()[0]["note"])
                    self.assertEqual([r for r in desk.requests if r["path"] != HEARTBEAT], [],
                                     "an image or the proposal went up after the local refusal")
                os.remove(self.events_file())

    def test_a_desk_that_answers_403_logs_the_scope_on_the_runs_page(self):
        """On a machine the stored entry lists the mirror's scopes, not what
        the desk minted, so the desk's 403 is the refusal that comes."""
        for where in ("upload", "proposal"):
            for machine in (False, True):
                with self.subTest(refused_at=where, on_a_machine=machine):
                    refusal = (403, {"error": "This token may not propose items."})
                    with self.desk(**{where: refusal}) as desk:
                        desk.answer("POST", HEARTBEAT, 200, {"session": {"id": "s1"}})
                        env = self.exported(desk)
                        if machine:
                            env[RUN_START_VARIABLE] = "start_1"
                        out = self.propose(self.plan(self.two()), env)
                        self.scope_refused(out, desk, machine)
                        note = self.escalated()[0]["note"]
                        sentence = "This token may not propose items."
                        self.assertIn(sentence, note)
                        self.assertIn(f"the desk refused it, and the token may lack Propose items ({PROPOSE_SCOPE})",
                                      note)
                        self.assertNotIn("lacks", note, "a desk's 403 is not always a missing scope")
                        self.assertLess(note.index("plan.json"), note.index(sentence))
                        self.assertEqual(out.stderr.count(sentence), 1, out.stderr)
                        sent = [r["path"] for r in desk.requests if r["path"] != HEARTBEAT]
                        self.assertEqual(sent, [IMAGES] if where == "upload" else [IMAGES, IMAGES, PROPOSALS])
                    os.remove(self.events_file())

    def test_a_long_403_sentence_does_not_cut_the_plan_file_from_the_line(self):
        """Gate 8. The desk's sentence comes after the plan file and the
        connect hint, so the 600-character cut takes the sentence's tail."""
        sentence = "Work is switched off for alydash, so it takes no proposals. " + "x" * 700
        with self.desk(upload=(403, {"error": sentence})) as desk:
            desk.answer("POST", HEARTBEAT, 200, {"session": {"id": "s1"}})
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        note = self.escalated()[0]["note"]
        self.assertIn(os.path.join(self.plans, "plan.json"), note)
        self.assertIn("/alydash:connect again", note)
        self.assertIn("Work is switched off for alydash", note)
        self.assertEqual(out.stderr.count("Work is switched off for alydash"), 1, out.stderr)

    def test_a_relative_plan_path_is_logged_absolute(self):
        plan = os.path.relpath(self.plan(self.two()), self.repo)
        with self.desk(proposal=(403, {"error": "This token may not propose items."})) as desk:
            desk.answer("POST", HEARTBEAT, 200, {"session": {"id": "s1"}})
            out = self.propose(plan, self.exported(desk))
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        absolute = os.path.realpath(os.path.join(self.repo, plan))
        self.assertIn(f"the plan file stays at {absolute}", self.escalated()[0]["note"])
        self.assertIn(absolute, out.stderr)

    def test_a_refusal_other_than_403_logs_nothing(self):
        with self.desk(proposal=(400, {"error": "The plan is not a proposal."})) as desk:
            out = self.propose(self.plan(self.two()), self.exported(desk))
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.escalated(), [])

    def events_file(self):
        found = [n for n in os.listdir(os.path.join(self.root, "boards")) if n.endswith(f"-{SLUG}.events.jsonl")][0]
        return os.path.join(self.root, "boards", found)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a file of mode 000")
    def test_an_image_that_cannot_be_read_is_refused_by_name_without_a_traceback(self):
        """Gate 8 (R2). Kept outside shots/, which clean() reads after every run."""
        os.makedirs(os.path.join(self.plans, "locked"))
        locked = self.image("locked/locked.png", png(2, 2))
        where = os.path.join(self.plans, locked)
        os.chmod(where, 0)
        self.addCleanup(os.chmod, where, 0o600)
        with self.desk() as desk:
            out = self.propose(self.plan([{"path": self.wide}, {"path": locked}]), self.exported(desk))
        self.refused(out, desk, locked, "could not be read", "nothing was sent")
        self.assertNotIn("Traceback", out.stderr)


if __name__ == "__main__":
    unittest.main()
