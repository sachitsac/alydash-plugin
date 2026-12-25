#!/usr/bin/env python3
"""ALYDAS-135, S4. What a run cost, from its transcripts, when Claude Code has
not yet written the session's `cost-state` line.

Every fixture is written under a temporary directory standing in for
~/.claude/projects, so no test reads a real transcript. The figures each test
expects are worked out by hand in the test from the price table in the plan,
not read back off `pipeline.PRICES`, so a price moved in the code is a price
somebody had to move twice.

  python3 -m unittest test_cost -v

Python 3.9+, stdlib only.
"""
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PIPELINE = os.path.join(HERE, "pipeline.py")
sys.path.insert(0, HERE)
import pipeline  # noqa: E402

from test_heartbeat import Listener, PROXY_VARIABLES, TOKEN_VARIABLE, URL_VARIABLE, WORK_ITEM_VARIABLE  # noqa: E402

# ALYDAS-861, S13. Where a desk and its kept prices are found: the two
# variables, the plugin's store, and the plugin's data folder. Taken out of
# every case, in this process and in every pipeline.py it starts, so a suite
# run inside a plugin session never prices by the machine's real desk file
# and never writes one.
CREDENTIALS_VARIABLE = "ALYDASH_CREDENTIALS"
DATA_VARIABLE = "CLAUDE_PLUGIN_DATA"
# ALYDAS-1029, S1: and the runner's chosen model, which a Sandboxed machine sets.
DESK_VARIABLES = (URL_VARIABLE, TOKEN_VARIABLE, CREDENTIALS_VARIABLE, DATA_VARIABLE, "ALYDASH_RUN_MODEL")


def desk_file_name(normalised):
    """The kept prices' file name for a desk, worked out here from the
    contract, not read back off pipeline.py: `prices-<SHA-256 hex>.json` of the
    desk URL as `same_desk` compares it, written out by hand in each case."""
    return "prices-" + hashlib.sha256(normalised.encode("utf-8")).hexdigest() + ".json"


def write_desk_file(folder, desk, rows):
    """A prices file as the plugin keeps it: `{desk, at, prices}`, mode 0600."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, desk_file_name(desk))
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"desk": desk, "at": "2026-12-12T00:00:00.000Z", "prices": rows}, f)
    os.chmod(path, 0o600)
    return path

SESSION = "11111111-2222-3333-4444-555555555555"
# Inside the phase window every test opens at 2026-01-01T00:00:00Z.
AT = "2026-01-01T00:01:00.000Z"
PHASE_START = "2026-01-01T00:00:00.000Z"
PHASE_END = "2026-01-01T01:00:00.000Z"


def message(model, usage, mid, at=AT):
    """One assistant line as Claude Code writes it."""
    return {"type": "assistant", "timestamp": at, "requestId": "req-" + mid,
            "message": {"id": mid, "model": model, "usage": usage}}


def usage(input=0, write_5m=None, write_1h=None, flat_write=None, read=0, output=0):
    """A usage object. With a split, the flat count is the split's sum, the way
    the transcripts carry both; `flat_write` alone is a transcript with no split."""
    u = {"input_tokens": input, "cache_read_input_tokens": read, "output_tokens": output}
    if write_5m is not None or write_1h is not None:
        u["cache_creation"] = {"ephemeral_5m_input_tokens": write_5m or 0,
                               "ephemeral_1h_input_tokens": write_1h or 0}
        u["cache_creation_input_tokens"] = (write_5m or 0) + (write_1h or 0)
    else:
        u["cache_creation_input_tokens"] = flat_write or 0
    return u


def cost_state(model_usage):
    return {"type": "cost-state", "sessionId": SESSION, "totalCostUSD": sum(m["costUSD"] for m in model_usage.values()),
            "totalAPIDuration": 1000, "modelUsage": model_usage}


class CostFixtures(unittest.TestCase):
    """The scratch projects folder and the helpers every cost case uses (S13:
    shared with DeskPricesCase without running CostCase's cases twice)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.projects = os.path.join(self.tmp.name, "home", ".claude", "projects")
        self.project = os.path.join(self.projects, "-scratch-project")
        os.makedirs(self.project)
        saved = pipeline.PROJECTS
        pipeline.PROJECTS = self.projects
        self.addCleanup(setattr, pipeline, "PROJECTS", saved)
        # S13. No desk and no data folder unless a case names its own.
        patched = mock.patch.dict(os.environ)
        patched.start()
        self.addCleanup(patched.stop)
        for name in DESK_VARIABLES:
            os.environ.pop(name, None)

    def write_transcript(self, lines):
        with open(os.path.join(self.project, SESSION + ".jsonl"), "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")

    def write_subagent(self, agent_id, lines):
        folder = os.path.join(self.project, SESSION, "subagents")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"agent-{agent_id}.jsonl"), "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")

    def usage_of_one_phase(self, desk=None):
        """compute_usage over one closed phase that spans every fixture message.
        S13: `desk` is the desk's price table, handed in; None reads the kept file."""
        run = {"phases": [{"n": 0, "name": "Frame"}]}
        events = [{"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"},
                  {"ts": PHASE_END, "session": SESSION, "phase": 0, "event": "done"}]
        if desk is None:
            pipeline.compute_usage(run, events)
        else:
            pipeline.compute_usage(run, events, desk)
        return run


class CostCase(CostFixtures):
    # ---------- the table, with no cost-state line ----------

    def test_a_transcript_with_no_cost_state_is_priced_from_the_table(self):
        """A live session has no cost-state line yet, so every message is priced
        per million tokens from the table: opus 4 in, 5 and 8 for the two cache
        writes, 0.20 read, 20 out."""
        self.write_transcript([
            message("claude-opus-5-5", usage(input=100_000, write_5m=300_000, write_1h=200_000,
                                             read=1_000_000, output=50_000), "m1"),
            # The same response written once per content block: counted once.
            message("claude-opus-5-5", usage(input=100_000, write_5m=300_000, write_1h=200_000,
                                             read=1_000_000, output=50_000), "m1"),
            # No split: the flat write is priced at the 5-minute rate.
            message("claude-opus-5-5", usage(flat_write=400_000), "m2"),
        ])
        # m1: 0.1 * 4 + 0.3 * 5 + 0.2 * 8 + 1.0 * 0.20 + 0.05 * 20
        #   = 0.40 + 1.50 + 1.60 + 0.20 + 1.00 = 4.70
        # m2: 0.4 * 5 = 2.00
        run = self.usage_of_one_phase()
        t = run["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 6.70, places=2)
        self.assertTrue(run["phases"][0]["telemetry"]["cost_known"])
        self.assertAlmostEqual(run["phases"][0]["telemetry"]["cost_usd"], 6.70, places=2)

    # ---------- the calibrated rate, matched by base id ----------

    def test_a_cost_state_keyed_with_a_suffix_prices_messages_without_one(self):
        """cost-state names the model `claude-opus-5-5[1m]` and every message says
        `claude-opus-5-5`. The calibrated rate is used, and the table is not added
        on top of it."""
        self.write_transcript([
            message("claude-opus-5-5", usage(input=500_000, output=100_000), "m1"),
            # $10 for 1,000,000 weighted tokens (input 1, output 5): $0.00001 each.
            cost_state({"claude-opus-5-5[1m]": {"inputTokens": 1_000_000, "outputTokens": 0,
                                                 "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                                 "costUSD": 10.0}}),
        ])
        # Weighted: 500,000 + 5 * 100,000 = 1,000,000, so $10.00 calibrated. The
        # table would say 0.5 * 4 + 0.1 * 20 = $4.00, and both at once $14.00.
        t = self.usage_of_one_phase()["telemetry"]
        self.assertTrue(t["cost_known"])
        self.assertAlmostEqual(t["cost_usd"], 10.00, places=2)

    # ---------- subagents ----------

    def test_a_subagents_cache_writes_are_counted_and_priced_per_message(self):
        """A subagent's transcript carries the same 5m/1h split, and each of its
        messages is priced by its own model, not dropped and not by the first."""
        self.write_transcript([message("claude-opus-5-5", usage(output=10_000), "main-1")])
        self.write_subagent("a1", [
            message("claude-opus-5-5", usage(write_1h=1_000_000), "sub-1"),
            message("claude-opus-5-5", usage(write_1h=1_000_000), "sub-1"),
            message("claude-sonnet-5", usage(output=100_000), "sub-2"),
        ])
        # main: 0.01 * 20 = 0.20. sub-1: 1.0 * 8 = 8.00, once. sub-2: 0.1 * 10 = 1.00.
        run = self.usage_of_one_phase()
        t = run["telemetry"]
        self.assertTrue(t["cost_known"])
        self.assertAlmostEqual(t["cost_usd"], 9.20, places=2)
        self.assertEqual(t["tokens"]["cache_write"], 1_000_000)
        self.assertEqual(t["agents"], 1)
        [row] = t["agent_rows"]
        self.assertAlmostEqual(row["cost_usd"], 9.00, places=2)

    # ---------- a model in neither source ----------

    def test_one_unpriced_message_makes_the_whole_cost_unknown_not_a_lower_bound(self):
        """The declared choice: a partial is unknown. A run that spent on a model
        with no price shows no cost, rather than a smaller number shown as the cost."""
        self.write_transcript([
            message("claude-opus-5-5", usage(output=100_000), "m1"),
            message("claude-mystery-9", usage(output=100_000), "m2"),
        ])
        run = self.usage_of_one_phase()
        for where, t in (("run", run["telemetry"]), ("phase", run["phases"][0]["telemetry"])):
            with self.subTest(where):
                self.assertFalse(t["cost_known"])
                self.assertIsNone(t["cost_usd"])
        self.assertEqual(pipeline.beat_totals(run)[1], None)

    def test_an_unknown_model_sends_no_cost_to_the_desk(self):
        """The beat after a phase that spent only on an unpriced model carries no
        `costUsd` key at all: not 0.0, which the desk prints as "$0.00", and not null."""
        home = os.path.join(self.tmp.name, "home")
        root = os.path.join(self.tmp.name, "docs")
        env = dict(os.environ)
        for name in DESK_VARIABLES + (WORK_ITEM_VARIABLE,) + PROXY_VARIABLES:
            env.pop(name, None)
        env.update({"HOME": home, "CLAUDE_CODE_SESSION_ID": SESSION})

        def run_pipeline(*args, extra=None):
            out = subprocess.run([sys.executable, PIPELINE, "--root", root] + list(args),
                                 capture_output=True, text=True, cwd=self.tmp.name, env={**env, **(extra or {})})
            self.assertEqual(out.returncode, 0, out.stderr)
            return out

        run_pipeline("init", "scratch", "--title", "Scratch", "--goal", "A scratch run.",
                      "--branch", "s4", "--date", "2026-01-01")
        # Phase 0 opened before the fixture's message, by hand, so the window
        # holds it whatever the clock says now.
        with open(os.path.join(root, "boards", "2026-01-01-scratch.events.jsonl"), "a") as f:
            f.write(json.dumps({"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"}) + "\n")
        self.write_transcript([message("claude-mystery-9", usage(input=1_000, output=100_000), "m1")])

        with Listener() as desk:
            run_pipeline("phase", "scratch", "1", "start", extra={URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n"})
            [body] = desk.bodies()
        # The tokens were counted, so the fixture was read; only the cost is unknown.
        self.assertEqual(body["tokens"], 101_000)
        self.assertNotIn("costUsd", body)

    # ---------- S3: at least, then exact ----------
    #
    # Sachit's ruling of 2026-09-26. The transcripts lack part of what Claude
    # Code bills (S4 measured 16 to 33% under), and Claude Code writes its own
    # total, `cost-state` -> `totalCostUSD`, only near a session's end. So the
    # beat sends that total as exact when every session of the run has one, and
    # the computed figure marked not exact otherwise.

    def beat_across(self, sessions):
        """The first beat of a run whose phase 0 opened in each of `sessions`
        in turn (one hand-written start per session, the way a resumed run
        logs), with `phase 1 start` run from the last, against a listener."""
        home = os.path.join(self.tmp.name, "home")
        root = os.path.join(self.tmp.name, "docs")
        env = dict(os.environ)
        for name in DESK_VARIABLES + (WORK_ITEM_VARIABLE,) + PROXY_VARIABLES:
            env.pop(name, None)
        env.update({"HOME": home, "CLAUDE_CODE_SESSION_ID": sessions[-1]})

        def run_pipeline(*args, extra=None):
            out = subprocess.run([sys.executable, PIPELINE, "--root", root] + list(args),
                                 capture_output=True, text=True, cwd=self.tmp.name, env={**env, **(extra or {})})
            self.assertEqual(out.returncode, 0, out.stderr)
            return out

        # --force, so a test may beat twice with different transcripts.
        run_pipeline("init", "scratch", "--title", "Scratch", "--goal", "A scratch run.",
                     "--branch", "s3", "--date", "2026-01-01", "--force")
        with open(os.path.join(root, "boards", "2026-01-01-scratch.events.jsonl"), "a") as f:
            for session in sessions:
                f.write(json.dumps({"ts": PHASE_START, "session": session, "phase": 0, "event": "start"}) + "\n")
        with Listener() as desk:
            run_pipeline("phase", "scratch", "1", "start", extra={URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n"})
            [body] = desk.bodies()
        return body

    def write_session(self, session, lines):
        with open(os.path.join(self.project, session + ".jsonl"), "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")

    def test_a_session_with_its_own_total_sends_that_total_as_the_exact_cost(self):
        """Claude Code's `totalCostUSD` is the bill, so it is the cost, and exact.
        The computed figure here would be $4.00 from the table; the total says 270.84."""
        self.write_transcript([
            message("claude-opus-5-5", usage(input=500_000, output=100_000), "m1"),
            dict(cost_state({"claude-opus-5-5[1m]": {"inputTokens": 1_000_000, "outputTokens": 0,
                                                      "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                                      "costUSD": 10.0}}), totalCostUSD=270.84),
        ])
        body = self.beat_across([SESSION])
        self.assertEqual(body["costUsd"], 270.84)
        self.assertIs(body["costExact"], True)

    def test_a_live_session_sends_the_computed_cost_marked_not_exact(self):
        """No cost-state yet: the table's figure, which is a floor, and says so."""
        self.write_transcript([message("claude-opus-5-5", usage(input=500_000, output=100_000), "m1")])
        body = self.beat_across([SESSION])
        # 0.5 * 4 + 0.1 * 20 = 4.00
        self.assertAlmostEqual(body["costUsd"], 4.00, places=2)
        self.assertIs(body["costExact"], False)

    def test_a_run_across_two_sessions_is_exact_only_when_both_have_their_total(self):
        """The declared choice. `session_cost_usd` sums the totals of the sessions
        that have one, so with one session still live it is a part, not the run's
        bill: the beat sends the computed figure, not exact. Once both have a
        total, the cost is their sum, exact."""
        other = "99999999-8888-7777-6666-555555555555"
        finished = cost_state({"claude-opus-5-5": {"inputTokens": 1, "outputTokens": 0, "cacheReadInputTokens": 0,
                                                   "cacheCreationInputTokens": 0, "costUSD": 100.0}})
        self.write_session(other, [message("claude-opus-5-5", usage(output=100_000), "o1"),
                                   dict(finished, sessionId=other)])
        self.write_transcript([message("claude-opus-5-5", usage(output=50_000), "m1")])
        body = self.beat_across([other, SESSION])
        self.assertIs(body["costExact"], False)
        self.assertNotAlmostEqual(body["costUsd"], 100.0, places=2)

        self.write_transcript([message("claude-opus-5-5", usage(output=50_000), "m1"),
                               dict(finished, totalCostUSD=25.5)])
        body = self.beat_across([other, SESSION])
        self.assertIs(body["costExact"], True)
        self.assertAlmostEqual(body["costUsd"], 125.5, places=2)

    def test_a_total_that_is_not_the_whole_bill_is_not_exact(self):
        """Two ways a `cost-state` line is not the bill: Claude Code says a model's
        cost was unknown to it, or the session carried on past the line (a total
        written, then more messages), so the total is from before them."""
        state = cost_state({"claude-opus-5-5": {"inputTokens": 1, "outputTokens": 0, "cacheReadInputTokens": 0,
                                                "cacheCreationInputTokens": 0, "costUSD": 50.0}})
        for label, lines in (
            ("unknown model cost", [message("claude-opus-5-5", usage(output=100_000), "m1"),
                                    dict(state, hasUnknownModelCost=True)]),
            ("messages after the total", [message("claude-opus-5-5", usage(output=100_000), "m1"), state,
                                          message("claude-opus-5-5", usage(output=100_000), "m2",
                                                  at="2026-01-01T00:02:00.000Z")]),
        ):
            with self.subTest(label):
                self.write_transcript(lines)
                body = self.beat_across([SESSION])
                self.assertIs(body["costExact"], False)
                self.assertNotEqual(body["costUsd"], 50.0)

    # Gate 8, F1. `claude --resume` writes a second `cost-state` line under the
    # same session id with a new `startTime`, and that line totals only the
    # resumed segment: in c77da73c (2026-09-24) the line at 2167 has
    # totalCostUSD 4.7517 and a modelUsage of 12 in, 6,032 out, 2,681,985 read,
    # 511,828 written, which are the resumed segment's own message tokens to
    # the token, while the two lines at 2057 and 2060 repeat $184.3217 under
    # the first startTime. So a session's bill is the last line of each
    # startTime, summed across startTimes: not the last line (4.75), and not
    # every line (373.39, which counts the repeat twice).

    def resumed(self, first_total=184.3217, resumed_total=4.751709, first_start=1790001328774,
                resumed_start=1790228401549):
        """c77da73c's shape: a segment, its total written twice, a resume, the resumed segment's own total."""
        first = cost_state({"claude-opus-5[1m]": {"inputTokens": 531_465, "outputTokens": 759_717,
                                                   "cacheReadInputTokens": 270_742_949,
                                                   "cacheCreationInputTokens": 3_301_786, "costUSD": first_total}})
        first["startTime"] = first_start
        second = cost_state({"claude-opus-5-5[1m]": {"inputTokens": 12, "outputTokens": 6_032,
                                                      "cacheReadInputTokens": 2_681_985,
                                                      "cacheCreationInputTokens": 511_828, "costUSD": resumed_total}})
        second["startTime"] = resumed_start
        return [
            message("claude-opus-5", usage(input=2_028, flat_write=1_041_092, read=94_912_510, output=204_467), "a1"),
            first, dict(first),
            message("claude-opus-5-5", usage(input=12, flat_write=511_828, read=2_681_985, output=6_032), "b1",
                    at="2026-01-01T00:30:00.000Z"),
            second,
        ]

    def test_a_resumed_session_s_cost_is_its_segments_added_up_and_exact(self):
        self.write_transcript(self.resumed())
        body = self.beat_across([SESSION])
        # 184.3217 + 4.751709 = 189.07, the bill; not 4.75, not 373.39.
        self.assertAlmostEqual(body["costUsd"], 189.07, places=2)
        self.assertIs(body["costExact"], True)

    def test_a_resumed_segment_with_no_total_yet_is_not_exact(self):
        """Resumed and still working: the first segment's total is not the bill."""
        lines = self.resumed()[:-1]
        self.write_transcript(lines)
        body = self.beat_across([SESSION])
        self.assertIs(body["costExact"], False)
        self.assertNotAlmostEqual(body["costUsd"], 184.32, places=2)

    def test_a_run_across_a_resumed_session_and_another_is_exact_as_their_sum(self):
        """costExact across sessions: every session has its bill, one of them in two segments."""
        other = "99999999-8888-7777-6666-555555555555"
        finished = cost_state({"claude-opus-5-5": {"inputTokens": 1, "outputTokens": 0, "cacheReadInputTokens": 0,
                                                   "cacheCreationInputTokens": 0, "costUSD": 10.0}})
        self.write_session(other, [message("claude-opus-5-5", usage(output=100_000), "o1"),
                                   dict(finished, sessionId=other, startTime=1)])
        self.write_transcript(self.resumed())
        body = self.beat_across([other, SESSION])
        self.assertIs(body["costExact"], True)
        self.assertAlmostEqual(body["costUsd"], 199.07, places=2)

    def test_an_unknown_cost_sends_neither_a_cost_nor_whether_it_is_exact(self):
        self.write_transcript([message("claude-mystery-9", usage(output=100_000), "m1")])
        body = self.beat_across([SESSION])
        self.assertNotIn("costUsd", body)
        self.assertNotIn("costExact", body)

    # ---------- the two cache writes ----------

    def test_a_one_hour_write_is_twice_input_and_a_five_minute_write_is_one_and_a_quarter(self):
        """For every model in the table, a million 1-hour write tokens cost twice a
        million input tokens, and a million 5-minute ones 1.25 times."""
        for model, input_price in (("claude-opus-5-5", 4.00), ("claude-sonnet-5", 2.00),
                                   ("claude-fable-5-1", 10.00), ("claude-haiku-4-5", 1.00),
                                   ("claude-haiku-4-5-20251001", 1.00)):
            with self.subTest(model):
                self.assertAlmostEqual(pipeline.price_message(model, usage(input=1_000_000)), input_price)
                self.assertAlmostEqual(pipeline.price_message(model, usage(write_1h=1_000_000)), 2 * input_price)
                self.assertAlmostEqual(pipeline.price_message(model, usage(write_5m=1_000_000)), 1.25 * input_price)
                self.assertAlmostEqual(pipeline.price_message(model, usage(flat_write=1_000_000)), 1.25 * input_price)

    def test_every_price_in_the_table_is_the_plans_price(self):
        """Gate 6, C13 and C15. Each of the five prices of every model, one token
        kind at a time, against the plan's table written out here. The loop is
        over `pipeline.PRICES` itself, so a model added to the code with no row
        here fails by name rather than going unpinned."""
        # Dollars per million: input, 5-minute write, 1-hour write, cache read, output.
        plan = {
            "claude-opus-5-5": (4.00, 5.00, 8.00, 0.20, 20.00),
            "claude-sonnet-5": (2.00, 2.50, 4.00, 0.20, 10.00),
            "claude-fable-5-1": (10.00, 12.50, 20.00, 0.25, 50.00),
            "claude-haiku-4-5": (1.00, 1.25, 2.00, 0.10, 5.00),
            "claude-haiku-4-5-20251001": (1.00, 1.25, 2.00, 0.10, 5.00),
            # ALYDAS-1029, S1 (I1): the Claude platform docs' pricing page, read 2026-12-21.
            "claude-fable-5-2": (8.00, 10.00, 16.00, 0.20, 40.00),
            "claude-opus-5": (5.00, 6.25, 10.00, 0.50, 25.00),
            "claude-sonnet-5-5": (2.00, 2.50, 4.00, 0.10, 10.00),
            "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
            "claude-opus-5-6": (4.00, 5.00, 8.00, 0.20, 20.00),
            "claude-sonnet-5-6": (2.00, 2.50, 4.00, 0.10, 10.00),
        }
        # ALYDAS-1029, S1. A tenth of a million of each kind, times ten: a
        # million of prompt would put Haiku 5.5 on its long tier (LONG_PRICES),
        # and this table pins the prices every prompt up to 100,000 pays.
        kinds = (("input", usage(input=100_000)), ("5-minute write", usage(write_5m=100_000)),
                 ("1-hour write", usage(write_1h=100_000)), ("cache read", usage(read=100_000)),
                 ("output", usage(output=100_000)))
        self.assertGreaterEqual(len(pipeline.PRICES), 5, "the price table is nearly empty")
        for model in pipeline.PRICES:
            self.assertIn(model, plan, f"{model} is priced in pipeline.py and pinned by nothing here")
            for (kind, one_million), price in zip(kinds, plan[model]):
                with self.subTest(model=model, kind=kind):
                    self.assertAlmostEqual(pipeline.price_message(model, one_million) * 10, price)

    def test_two_cost_state_keys_with_one_base_are_pooled_into_one_rate(self):
        """Gate 6, C12. A session that switched context size writes both
        `claude-opus-5-5` and `claude-opus-5-5[1m]` in one `modelUsage`. The
        messages say `claude-opus-5-5`, so they are priced at the pooled rate:
        both keys' dollars over both keys' weighted tokens, not whichever key
        was read last and not either one alone."""
        self.write_transcript([
            message("claude-opus-5-5", usage(input=1_000_000), "m1"),
            cost_state({
                # $10 for 1,000,000 weighted: $0.00001 each.
                "claude-opus-5-5": {"inputTokens": 1_000_000, "outputTokens": 0, "cacheReadInputTokens": 0,
                                    "cacheCreationInputTokens": 0, "costUSD": 10.0},
                # $30 for 1,000,000 weighted: $0.00003 each.
                "claude-opus-5-5[1m]": {"inputTokens": 1_000_000, "outputTokens": 0, "cacheReadInputTokens": 0,
                                        "cacheCreationInputTokens": 0, "costUSD": 30.0},
            }),
        ])
        # Pooled: $40 over 2,000,000 weighted = $0.00002 each, so the message's
        # 1,000,000 weighted is $20.00. Either key alone says $10 or $30, and
        # the table $4.
        t = self.usage_of_one_phase()["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 20.00, places=2)

    # ---------- Gate 6: a <synthetic> line costs nothing ----------
    #
    # Claude Code writes an assistant line with `model: "<synthetic>"` and an
    # all-zero usage for "API Error: 500", "went to sleep mid-response" and
    # "Login expired". A survey of this machine's transcripts on 2026-09-26
    # found 62 such lines in 32 files, every one of them all zero, shaped as
    # SYNTHETIC_USAGE below (copied from a real line, content left out).

    SYNTHETIC_USAGE = {"cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0},
                       "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "inference_geo": None,
                       "input_tokens": 0, "iterations": None, "output_tokens": 0, "output_tokens_details": None,
                       "server_tool_use": {"web_fetch_requests": 0, "web_search_requests": 0},
                       "service_tier": None, "speed": None}

    def synthetic(self, mid, at="2026-01-01T00:02:00.000Z", usage_=None):
        line = message("<synthetic>", usage_ or self.SYNTHETIC_USAGE, mid, at=at)
        line["message"]["content"] = [{"type": "text", "text": "API Error: 500"}]
        return line

    def test_a_synthetic_line_with_no_usage_costs_nothing_and_leaves_the_cost_known(self):
        """One API error in a session used to make the whole run's cost unknown.
        It is skipped: the run, the phase and a subagent keep their price."""
        self.write_transcript([message("claude-opus-5-5", usage(input=500_000, output=100_000), "m1"),
                               self.synthetic("syn-1")])
        self.write_subagent("a1", [message("claude-sonnet-5", usage(output=100_000), "sub-1"),
                                   self.synthetic("syn-2")])
        # m1: 0.5 * 4 + 0.1 * 20 = 4.00. sub-1: 0.1 * 10 = 1.00.
        run = self.usage_of_one_phase()
        for where, t in (("run", run["telemetry"]), ("phase", run["phases"][0]["telemetry"])):
            with self.subTest(where):
                self.assertTrue(t["cost_known"], t.get("cost_note"))
                self.assertAlmostEqual(t["cost_usd"], 5.00, places=2)
        [row] = run["telemetry"]["agent_rows"]
        self.assertAlmostEqual(row["cost_usd"], 1.00, places=2)
        self.assertEqual(row["model"], "claude-sonnet-5")
        self.assertAlmostEqual(pipeline.beat_totals(run)[1], 5.00, places=2)

    def test_a_synthetic_line_after_the_total_leaves_the_total_exact(self):
        """A zero-usage line spent nothing, so a total written before it is still the bill."""
        self.write_transcript([
            message("claude-opus-5-5", usage(input=500_000, output=100_000), "m1"),
            dict(cost_state({"claude-opus-5-5": {"inputTokens": 1_000_000, "outputTokens": 0,
                                                  "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                                  "costUSD": 10.0}}), totalCostUSD=270.84),
            self.synthetic("syn-1", at="2026-01-01T00:03:00.000Z"),
        ])
        body = self.beat_across([SESSION])
        self.assertIs(body["costExact"], True)
        self.assertEqual(body["costUsd"], 270.84)

    def test_a_synthetic_line_that_did_spend_is_still_unpriced(self):
        """Only an all-zero synthetic line is nothing. One that carries tokens
        (none has been seen, but nothing says it cannot) has no price, so the
        cost is unknown, as for any unpriced model."""
        self.write_transcript([message("claude-opus-5-5", usage(output=100_000), "m1"),
                               self.synthetic("syn-1", usage_=dict(self.SYNTHETIC_USAGE, output_tokens=7))])
        t = self.usage_of_one_phase()["telemetry"]
        self.assertFalse(t["cost_known"])
        self.assertIsNone(t["cost_usd"])
        self.assertIn("<synthetic>", t["cost_note"])

    def test_a_suffixed_or_dated_model_is_priced_as_its_base(self):
        """`[1m]` is dropped, and a date the table does not list is its base."""
        self.assertAlmostEqual(pipeline.price_message("claude-opus-5-5[1m]", usage(output=1_000_000)), 20.00)
        self.assertAlmostEqual(pipeline.price_message("claude-sonnet-5-20260101", usage(output=1_000_000)), 10.00)
        self.assertIsNone(pipeline.price_message("claude-mystery-9", usage(output=1_000_000)))


# ---------- ALYDAS-861, S13: the desk's prices ----------
#
# A price set on the desk's Spend page reaches a pipeline run's beat through a
# file the plugin's data folder keeps for that desk (S9's contract): a beat
# asks `prices: true`, the reply's rows are kept, and the next count prices by
# them. Precedence, whole: Claude Code's exact session total, then a session's
# calibrated rate, then the desk's price, then `PRICES`, then unpriced.
#
# Every source gives its own figure for the one message these cases price,
# 500,000 input and 100,000 output on claude-opus-5-5, so a wrong order cannot
# pass by coincidence:
#   PRICES          0.5 * 4 + 0.1 * 20            =   4.00
#   the desk        0.5 * 6 + 0.1 * 30            =   6.00
#   calibrated      $10 per 1,000,000 weighted    =  10.00
#   the total       totalCostUSD                  = 270.84

DESK_OPUS = [6.0, 7.5, 12.0, 0.6, 30.0]
# A model PRICES does not list: 0.001 * 3 + 0.1 * 15 = 1.503.
DESK_MYSTERY = [3.0, 3.75, 6.0, 0.3, 15.0]
# A model the desk lists by its base only, for a dated id: 0.5 * 5 + 0.1 * 25 = 5.00.
DESK_NEW = [5.0, 6.25, 10.0, 0.5, 25.0]


def opus_message(mid="m1"):
    return message("claude-opus-5-5", usage(input=500_000, output=100_000), mid)


def opus_cost_state(**extra):
    """$10 for 1,000,000 weighted tokens on opus, so the message above is $10.00 calibrated."""
    return dict(cost_state({"claude-opus-5-5": {"inputTokens": 1_000_000, "outputTokens": 0,
                                                 "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                                 "costUSD": 10.0}}), **extra)


class DeskPricesCase(CostFixtures):
    """S13. CostCase's fixtures, and only these cases."""

    def test_a_model_the_desk_prices_is_priced_by_the_desk_over_prices(self):
        """A desk figure that differs from PRICES for a model both list wins: $6.00, not $4.00."""
        self.write_transcript([opus_message()])
        t = self.usage_of_one_phase(desk={"claude-opus-5-5": tuple(DESK_OPUS)})["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 6.00, places=2)
        # And with no desk table, PRICES as before.
        t = self.usage_of_one_phase(desk={})["telemetry"]
        self.assertAlmostEqual(t["cost_usd"], 4.00, places=2)

    def test_a_model_only_the_desk_prices_makes_the_run_s_cost_known(self):
        """With no desk price claude-mystery-9 makes the cost unknown; with one it is known."""
        self.write_transcript([message("claude-mystery-9", usage(input=1_000, output=100_000), "m1")])
        t = self.usage_of_one_phase(desk={})["telemetry"]
        self.assertFalse(t["cost_known"])
        t = self.usage_of_one_phase(desk={"claude-mystery-9": tuple(DESK_MYSTERY)})["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 1.50, places=2)
        self.assertIn("the desk's prices", t["cost_note"])

    def test_claude_code_s_exact_session_total_still_wins_over_a_desk_price(self):
        """The total is the bill: $270.84 exact, whatever the desk says opus costs."""
        self.write_transcript([opus_message(), opus_cost_state(totalCostUSD=270.84)])
        run = self.usage_of_one_phase(desk={"claude-opus-5-5": tuple(DESK_OPUS)})
        self.assertEqual(pipeline.beat_cost(run), (270.84, True))

    def test_a_session_s_calibrated_rate_still_wins_over_a_desk_price(self):
        """A session with its cost line prices opus at its own rate, $10.00, not the desk's $6.00.
        The line says a model's cost was unknown, so the total is not exact and the computed figure is sent."""
        self.write_transcript([opus_message(), opus_cost_state(hasUnknownModelCost=True)])
        run = self.usage_of_one_phase(desk={"claude-opus-5-5": tuple(DESK_OPUS)})
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 10.00, places=2)
        self.assertEqual(pipeline.beat_cost(run), (10.0, False))

    def test_a_dated_id_only_the_desk_lists_is_keyed_alike_so_its_calibrated_rate_is_used(self):
        """The desk lists `claude-new-7`; the cost line and the message both say
        `claude-new-7-20260101`. `calibrate_rates` and `message_cost` must resolve
        the dated id to one base, or the message misses its $10.00 calibrated
        rate and is priced by the desk's $5.00."""
        desk = {"claude-new-7": tuple(DESK_NEW)}
        self.assertEqual(pipeline.base_model("claude-new-7-20260101", desk), "claude-new-7")
        self.assertEqual(pipeline.base_model("claude-new-7-20260101"), "claude-new-7-20260101")
        self.write_transcript([
            message("claude-new-7-20260101", usage(input=500_000, output=100_000), "m1"),
            cost_state({"claude-new-7-20260101": {"inputTokens": 1_000_000, "outputTokens": 0,
                                                  "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                                  "costUSD": 10.0}}),
        ])
        t = self.usage_of_one_phase(desk=desk)["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 10.00, places=2)

    def test_price_message_reads_the_desk_then_prices(self):
        """The desk's figure for a model it lists; PRICES for one it does not; None for one in neither."""
        desk = {"claude-opus-5-5": tuple(DESK_OPUS)}
        self.assertAlmostEqual(pipeline.price_message("claude-opus-5-5[1m]", usage(output=1_000_000), desk), 30.00)
        self.assertAlmostEqual(pipeline.price_message("claude-sonnet-5", usage(output=1_000_000), desk), 10.00)
        self.assertIsNone(pipeline.price_message("claude-mystery-9", usage(output=1_000_000), desk))
        self.assertAlmostEqual(pipeline.message_cost("claude-opus-5-5", usage(output=1_000_000), {}, desk), 30.00)

    # ---------- the kept file ----------

    def point_at(self, folder, desk="https://desk.example"):
        os.environ.update({URL_VARIABLE: desk, TOKEN_VARIABLE: "t0k3n", DATA_VARIABLE: folder})

    def test_the_kept_file_for_the_run_s_desk_is_read(self):
        folder = os.path.join(self.tmp.name, "data")
        write_desk_file(folder, "https://desk.example", [{"model": "claude-opus-5-5", "figures": DESK_OPUS}])
        self.point_at(folder)
        self.assertEqual(pipeline.desk_prices(), {"claude-opus-5-5": tuple(DESK_OPUS)})
        # And compute_usage reads it by itself.
        self.write_transcript([opus_message()])
        self.assertAlmostEqual(self.usage_of_one_phase()["telemetry"]["cost_usd"], 6.00, places=2)

    def test_no_file_or_a_malformed_one_prices_by_prices_alone(self):
        """Missing, not JSON, the wrong shape, a figure that is no price, or another desk's: `{}`, and $4.00."""
        folder = os.path.join(self.tmp.name, "data")
        self.point_at(folder)
        self.write_transcript([opus_message()])
        good = [{"model": "claude-opus-5-5", "figures": DESK_OPUS}]
        path = os.path.join(folder, desk_file_name("https://desk.example"))
        cases = {
            "no file": None,
            "not JSON": "{",
            "a list": json.dumps([]),
            "prices not a list": json.dumps({"desk": "https://desk.example", "prices": {"a": 1}}),
            "four figures": json.dumps({"desk": "https://desk.example",
                                        "prices": [{"model": "claude-opus-5-5", "figures": DESK_OPUS[:4]}]}),
            "a negative figure": json.dumps({"desk": "https://desk.example",
                                             "prices": [{"model": "claude-opus-5-5", "figures": [-1, 1, 1, 1, 1]}]}),
            "NaN": '{"desk": "https://desk.example", "prices": [{"model": "claude-opus-5-5", '
                   '"figures": [NaN, 1, 1, 1, 1]}]}',
            "a true figure": json.dumps({"desk": "https://desk.example",
                                         "prices": [{"model": "claude-opus-5-5", "figures": [True, 1, 1, 1, 1]}]}),
            "a nameless row": json.dumps({"desk": "https://desk.example", "prices": [{"figures": DESK_OPUS}]}),
            "another desk's": json.dumps({"desk": "https://other.example", "prices": good}),
        }
        os.makedirs(folder, exist_ok=True)
        for name, text in cases.items():
            with self.subTest(name):
                if os.path.exists(path):
                    os.remove(path)
                if text is not None:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(text)
                self.assertEqual(pipeline.desk_prices(), {})
                self.assertAlmostEqual(self.usage_of_one_phase()["telemetry"]["cost_usd"], 4.00, places=2)

    def test_with_no_desk_the_file_is_not_read(self):
        """No token: no desk to price for, so even a file in the folder is not read."""
        folder = os.path.join(self.tmp.name, "data")
        write_desk_file(folder, "https://desk.example", [{"model": "claude-opus-5-5", "figures": DESK_OPUS}])
        os.environ.update({URL_VARIABLE: "https://desk.example", DATA_VARIABLE: folder})
        self.assertEqual(pipeline.desk_prices(), {})

    def test_the_file_s_path_is_the_contract_s(self):
        """`prices-<SHA-256 hex of the desk as same_desk compares it>.json` in the
        folder of ALYDASH_CREDENTIALS, else CLAUDE_PLUGIN_DATA; absolute paths only."""
        store = os.path.join(self.tmp.name, "store")
        data = os.path.join(self.tmp.name, "plugin-data")
        credentials = os.path.join(store, "credentials.json")
        vectors = {
            "https://desk.example": "https://desk.example",
            "https://Desk.Example/": "https://desk.example",
            "HTTPS://desk.example//": "https://desk.example",
            "https://desk.example:443": "https://desk.example:443",
            "https://desk.example/team/": "https://desk.example/team",
            "http://alydash.localhost:3000": "http://alydash.localhost:3000",
        }
        for url, normalised in vectors.items():
            with self.subTest(url):
                self.assertEqual(pipeline.desk_prices_path(url, credentials, data),
                                 os.path.join(store, desk_file_name(normalised)))
        self.assertEqual(pipeline.desk_prices_path("https://desk.example", "", data),
                         os.path.join(data, desk_file_name("https://desk.example")))
        self.assertEqual(pipeline.desk_prices_path("https://desk.example", "store/credentials.json", data),
                         os.path.join(data, desk_file_name("https://desk.example")))
        self.assertIsNone(pipeline.desk_prices_path("https://desk.example", None, None))
        self.assertIsNone(pipeline.desk_prices_path("https://desk.example", "", "plugin-data"))
        # A URL that names no desk has no file: no scheme, a port that is no number or too large.
        for url in ("desk.example", "https://desk.example:abc", "https://desk.example:70000"):
            with self.subTest(url):
                self.assertIsNone(pipeline.desk_prices_path(url, credentials, data))

    def test_the_hash_is_s9_s_hash(self):
        """S9's vectors, word for word from its report's "Prices file contract"
        (pinned there in tests/plugin/usage.test.ts): key and SHA-256 hex."""
        vectors = {
            "https://alydash.vercel.app": ("https://alydash.vercel.app",
                                           "18d7c995b2a5c92d33a19fd0b9f17626f6beddc5f2e3c4fb0566a3c2d2a610c4"),
            "https://Alydash.Vercel.App/": ("https://alydash.vercel.app",
                                            "18d7c995b2a5c92d33a19fd0b9f17626f6beddc5f2e3c4fb0566a3c2d2a610c4"),
            "HTTPS://alydash.vercel.app:443//": ("https://alydash.vercel.app:443",
                                                 "26d7325edb096894f31e9405a9d1345c5bd60216bdf4622cb1349d54d7095495"),
            "http://desk.localhost:3000": ("http://desk.localhost:3000",
                                           "7c1449574b63b48859f1cb0d070d1c3d9441c1697c0704a7ebb9e37165a7aee1"),
            "http://user:pw@[::1]:8080/desk/?q=1#f": ("http://::1:8080/desk",
                                                       "f0bf95b76bc18c88770ad873252c3fc712a456245366901f047cf7a0348309b8"),
        }
        for url, (key, digest) in vectors.items():
            with self.subTest(url):
                self.assertEqual(pipeline.desk_key(url), key)
                self.assertEqual(pipeline.desk_prices_path(url, "", "/data"), f"/data/prices-{digest}.json")

    def test_a_row_that_is_no_price_is_left_out_of_the_read_and_the_rest_read(self):
        folder = os.path.join(self.tmp.name, "data")
        write_desk_file(folder, "https://desk.example", [
            {"model": "claude-opus-5-5", "figures": DESK_OPUS},
            {"model": "claude-dear", "figures": [1000.01, 1, 1, 1, 1]},
            {"model": "a name with spaces", "figures": [1, 1, 1, 1, 1]},
            {"model": "claude-four", "figures": [1, 1, 1, 1]},
        ])
        self.point_at(folder)
        self.assertEqual(pipeline.desk_prices(), {"claude-opus-5-5": tuple(DESK_OPUS)})

    def test_the_shared_fixture_keeps_the_rows_the_desk_and_the_hook_keep(self):
        """Gate 6 d1 and d9: desk_price_rows_fixture.json, which the desk repo
        can run through the hook's rowsOf too. A figure of 1000 is kept and
        1000.01 is not; Bedrock and Vertex names (`:`, `[`, `]`) are kept; a
        trailing slash, a space or a row with no figures is not. The reply's
        rows and the file's read keep the same set."""
        with open(os.path.join(HERE, "desk_price_rows_fixture.json"), encoding="utf-8") as f:
            fixture = json.load(f)
        self.assertEqual(pipeline.desk_price_rows(fixture["rows"]), fixture["kept"])
        folder = os.path.join(self.tmp.name, "data")
        write_desk_file(folder, "https://desk.example", fixture["rows"])
        self.point_at(folder)
        self.assertEqual(pipeline.desk_prices(),
                         {row["model"]: tuple(float(f) for f in row["figures"]) for row in fixture["kept"]})

    # ---------- the criterion, end to end ----------

    def two_beats(self, reply, extra):
        """`phase 1 start` then `phase 1 done` of a scratch run whose phase 0
        opened before the fixture's message, each a fresh pipeline.py, against
        one listener answering `reply`. Answers the two bodies and the second
        command's stderr."""
        home = os.path.join(self.tmp.name, "home")
        root = os.path.join(self.tmp.name, "docs")
        env = dict(os.environ)
        for name in DESK_VARIABLES + (WORK_ITEM_VARIABLE,) + PROXY_VARIABLES:
            env.pop(name, None)
        env.update({"HOME": home, "CLAUDE_CODE_SESSION_ID": SESSION})

        def run_pipeline(*args, more=None):
            out = subprocess.run([sys.executable, PIPELINE, "--root", root] + list(args),
                                 capture_output=True, text=True, cwd=self.tmp.name, env={**env, **(more or {})})
            self.assertEqual(out.returncode, 0, out.stderr)
            return out

        run_pipeline("init", "scratch", "--title", "Scratch", "--goal", "A scratch run.",
                     "--branch", "s13", "--date", "2026-01-01")
        with open(os.path.join(root, "boards", "2026-01-01-scratch.events.jsonl"), "a") as f:
            f.write(json.dumps({"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"}) + "\n")
        with Listener(reply=reply) as desk:
            more = {URL_VARIABLE: desk.url, TOKEN_VARIABLE: "t0k3n", **extra}
            run_pipeline("phase", "scratch", "1", "start", more=more)
            out = run_pipeline("phase", "scratch", "1", "done", "--force", "a scratch run", more=more)
            bodies = desk.bodies()
            url = desk.url
        return bodies, out.stderr, url

    def test_a_price_set_on_the_desk_prices_the_next_beat(self):
        """The item's criterion for a pipeline run: a model Claude Code gives no
        figure for and PRICES does not list sends no cost; the desk answers
        with its price; the next beat, a fresh process, sends that price's
        figure, marked not exact."""
        self.write_transcript([message("claude-mystery-9", usage(input=1_000, output=100_000), "m1")])
        store = os.path.join(self.tmp.name, "store")
        os.makedirs(store)
        reply = {"session": {"id": "s1"}, "prices": [{"model": "claude-mystery-9", "figures": DESK_MYSTERY}]}
        (first, second), said, url = self.two_beats(
            reply, {CREDENTIALS_VARIABLE: os.path.join(store, "credentials.json")})
        self.assertIs(first["prices"], True)
        self.assertNotIn("costUsd", first)
        self.assertEqual(first["tokens"], 101_000)
        self.assertIs(second["prices"], True)
        self.assertAlmostEqual(second["costUsd"], 1.50, places=2)
        self.assertIs(second["costExact"], False)
        kept = os.path.join(store, desk_file_name(url))
        self.assertEqual(stat.S_IMODE(os.stat(kept).st_mode), 0o600)
        self.assertNotIn("prices", said)


# ---------- ALYDAS-1029, S1: today's models, Haiku 5.5's long tier, and the model a session used ----------

# The distinct models in this machine's 30 days of transcripts, plus Sonnet 5.5
# (the item) and Opus 5 and Sonnet 5 (still sold), per the 2026-12-21 design.
CURRENT_MODELS = ["claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5",
                  "claude-opus-5", "claude-sonnet-5"]


def advised(model, use, advisor, advisor_use, mid, at=AT):
    """A main-session message whose usage carries an advisor call, as Claude
    Code writes one: the advisor's tokens and model only in `iterations`."""
    line = message(model, dict(use, iterations=[dict(use, type="message"),
                                                dict(advisor_use, type="advisor_message", model=advisor)]), mid, at)
    return line


class ModelCase(CostFixtures):
    def test_every_current_model_is_priced(self):
        for model in CURRENT_MODELS:
            with self.subTest(model=model):
                self.assertIsNotNone(pipeline.price_message(model, usage(output=1_000_000)),
                                     f"{model} has no price, so a run on it shows no cost")

    def test_haiku_5_5_is_priced_at_its_long_tier_only_over_100k_of_prompt(self):
        """The prompt is input plus cache read plus cache write. 100,000 is not
        over; 100,001 is. Low (0.10 in, 0.50 out), long (0.50 in, 2.50 out)."""
        at = lambda u: pipeline.price_message("claude-haiku-5-5", u)
        # 0.1 * 0.10 + 0.1 * 0.50 = 0.06
        self.assertAlmostEqual(at(usage(input=100_000, output=100_000)), 0.06)
        # 0.100001 * 0.50 + 0.1 * 2.50 = 0.3000005
        self.assertAlmostEqual(at(usage(input=100_001, output=100_000)), 0.3000005)
        # 1 in, 60,000 read, 40,000 written: 100,001 of prompt, so long:
        # 0.000001 * 0.50 + 0.06 * 0.05 + 0.04 * 0.625 = 0.0280005 (low would be 0.0056001)
        self.assertAlmostEqual(at(usage(input=1, read=60_000, write_5m=40_000)), 0.0280005)

    def test_the_control_a_model_with_one_tier_is_priced_alike_either_side_of_100k(self):
        at = lambda u: pipeline.price_message("claude-opus-5-5", u)
        # 0.1 * 4 + 0.1 * 20 = 2.40, and 0.100001 * 4 + 2.0 = 2.400004
        self.assertAlmostEqual(at(usage(input=100_000, output=100_000)), 2.40)
        self.assertAlmostEqual(at(usage(input=100_001, output=100_000)), 2.400004)

    def test_a_desk_price_replaces_both_of_haiku_5_5_s_tiers(self):
        """Ask 6f1d0631: a Spend price is one tuple, and it prices a long message too."""
        desk = {"claude-haiku-5-5": (1.0, 1.25, 2.0, 0.1, 5.0)}
        self.assertAlmostEqual(pipeline.price_message("claude-haiku-5-5", usage(input=300_000), desk), 0.30)

    def test_a_calibrated_haiku_5_5_rate_does_not_price_a_long_message(self):
        """L2. Calibration cannot be split by tier, so a model with a long tier
        is priced per message at list even when its session has a rate."""
        self.write_transcript([
            message("claude-haiku-5-5", usage(input=300_000), "h1"),
            # $10 per 1,000,000 weighted: the message would be $3.00 calibrated.
            cost_state({"claude-haiku-5-5": {"inputTokens": 1_000_000, "outputTokens": 0,
                                              "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                              "costUSD": 10.0}}),
        ])
        # 0.3 * 0.50 = 0.15, the long tier
        self.assertAlmostEqual(self.usage_of_one_phase()["phases"][0]["telemetry"]["cost_usd"], 0.15, places=2)

    def test_the_phase_names_the_main_session_s_model_and_every_model_with_its_role(self):
        """The main model is the main session's with the most output, even when
        a subagent spent more on another; subagents and the advisor are listed."""
        self.write_transcript([
            message("claude-opus-5-5[1m]", usage(output=1_000), "m1"),
            message("claude-haiku-5-5", usage(output=50), "m2"),
            advised("claude-opus-5-5", usage(output=10), "claude-fable-5-2", usage(input=90_000, output=5_000), "m3"),
        ])
        self.write_subagent("a1", [message("claude-sonnet-5-5", usage(output=1_000_000), "s1")])
        run = self.usage_of_one_phase()
        t = run["phases"][0]["telemetry"]
        self.assertEqual(t["model"], "claude-opus-5-5")
        self.assertEqual(t["models"], [{"model": "claude-opus-5-5", "role": "main"},
                                       {"model": "claude-haiku-5-5", "role": "main"},
                                       {"model": "claude-sonnet-5-5", "role": "subagent"},
                                       {"model": "claude-fable-5-2", "role": "advisor"}])
        self.assertEqual(run["model"], "claude-opus-5-5")

    def test_a_phase_with_no_main_message_names_no_model_and_the_run_keeps_the_latest(self):
        run = {"phases": [{"n": 0, "name": "Frame"}, {"n": 1, "name": "Brainstorm"}]}
        self.write_transcript([message("claude-sonnet-5-5", usage(output=10), "m1", at="2026-01-01T00:01:00.000Z")])
        events = [{"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"},
                  {"ts": "2026-01-01T00:30:00.000Z", "session": SESSION, "phase": 0, "event": "done"},
                  {"ts": "2026-01-01T00:31:00.000Z", "session": SESSION, "phase": 1, "event": "start"},
                  {"ts": PHASE_END, "session": SESSION, "phase": 1, "event": "done"}]
        pipeline.compute_usage(run, events, {})
        self.assertEqual(run["phases"][0]["telemetry"]["model"], "claude-sonnet-5-5")
        self.assertIsNone(run["phases"][1]["telemetry"]["model"])
        self.assertEqual(run["model"], "claude-sonnet-5-5")

    def test_the_chosen_model_is_read_from_the_runner_and_kept_when_it_is_unset(self):
        """I2, and the lead's ruling: ALYDASH_RUN_MODEL when set; unset, the
        ledger keeps what it had (the runner's own calls do not carry it)."""
        os.environ["ALYDASH_RUN_MODEL"] = "claude-opus-5-5"
        run = self.usage_of_one_phase()
        self.assertEqual(run["chosen_model"], "claude-opus-5-5")
        os.environ.pop("ALYDASH_RUN_MODEL")
        pipeline.compute_usage(run, [], {})
        self.assertEqual(run["chosen_model"], "claude-opus-5-5")
        fresh = self.usage_of_one_phase()
        self.assertIsNone(fresh["chosen_model"])

    def test_model_name_and_the_wrong_model_sentence(self):
        self.assertEqual(pipeline.model_name("claude-opus-5-5"), "Opus 5.5")
        self.assertEqual(pipeline.model_name("claude-fable-5-2"), "Fable 5.2")
        self.assertEqual(pipeline.model_name("claude-sonnet-5"), "Sonnet 5")
        self.assertEqual(pipeline.model_name("claude-opus-5-5[1m]"), "Opus 5.5")
        self.assertEqual(pipeline.model_name("gpt-9"), "gpt-9")
        self.assertEqual(pipeline.wrong_model_sentence("claude-opus-5-5", "claude-sonnet-5-5"),
                         "It ran on Sonnet 5.5, not Opus 5.5 as chosen.")
        self.assertIsNone(pipeline.wrong_model_sentence("claude-opus-5-5", "claude-opus-5-5[1m]"))
        self.assertIsNone(pipeline.wrong_model_sentence(None, "claude-sonnet-5-5"))
        self.assertIsNone(pipeline.wrong_model_sentence("claude-opus-5-5", None))


def calibrated(model, cost_usd):
    """A cost-state entry: `cost_usd` for 1,000,000 weighted tokens (all input)."""
    return {model: {"inputTokens": 1_000_000, "outputTokens": 0, "cacheReadInputTokens": 0,
                    "cacheCreationInputTokens": 0, "costUSD": cost_usd}}


class AdvisorCostCase(CostFixtures):
    """ALYDAS-1062. Claude Code writes an advisor call only as an `iterations`
    entry of type `advisor_message`, and the message's top-level usage leaves
    its tokens out, so a phase's cost counts each such entry itself, priced at
    the advisor's own model. List prices: opus 5.5 is 4 in and 20 out, fable 5.2
    8 in and 40 out, sonnet 5.5 10 out, per million tokens."""

    def test_a_main_session_advisor_call_is_priced_at_the_advisor_s_model(self):
        self.write_transcript([
            advised("claude-opus-5-5", usage(output=100_000), "claude-fable-5-2",
                    usage(input=500_000, output=50_000), "m1"),
        ])
        # Carrier: 0.1 * 20 = 2.00. Advisor at fable: 0.5 * 8 + 0.05 * 40 = 6.00.
        # At opus it would be 3.00 (5.00 in all); every iteration summed, 10.00.
        run = self.usage_of_one_phase()
        for where, t in (("run", run["telemetry"]), ("phase", run["phases"][0]["telemetry"])):
            with self.subTest(where):
                self.assertTrue(t["cost_known"], t.get("cost_note"))
                self.assertAlmostEqual(t["cost_usd"], 8.00, places=2)

    def test_a_subagent_s_advisor_call_is_in_its_phase_and_its_row(self):
        self.write_transcript([message("claude-opus-5-5", usage(output=10_000), "main-1")])
        self.write_subagent("a1", [
            advised("claude-sonnet-5-5", usage(output=100_000), "claude-fable-5-2",
                    usage(input=250_000, output=25_000), "s1"),
        ])
        # main 0.20. Subagent: carrier 0.1 * 10 = 1.00, advisor 0.25 * 8 + 0.025 * 40 = 3.00.
        run = self.usage_of_one_phase()
        t = run["phases"][0]["telemetry"]
        self.assertTrue(t["cost_known"], run["telemetry"].get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 4.20, places=2)
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 4.20, places=2)
        [row] = t["agent_list"]
        self.assertAlmostEqual(row["cost_usd"], 4.00, places=2)

    def test_every_advisor_call_in_one_message_is_counted(self):
        use = usage(output=50_000)
        line = message("claude-opus-5-5", dict(use, iterations=[
            dict(use, type="message"),
            dict(usage(input=500_000), type="advisor_message", model="claude-fable-5-2"),
            dict(usage(), type="message"),
            dict(usage(output=100_000), type="advisor_message", model="claude-opus-5-5"),
        ]), "m1")
        self.write_transcript([line])
        # Carrier 0.05 * 20 = 1.00; fable 0.5 * 8 = 4.00; opus 0.1 * 20 = 2.00.
        self.assertAlmostEqual(self.usage_of_one_phase()["phases"][0]["telemetry"]["cost_usd"], 7.00, places=2)

    def test_an_advisor_call_counts_only_in_the_phase_that_holds_its_message(self):
        """And a phase with no advisor call costs what it did before, with or
        without an `iterations` list that names no advisor."""
        plain = usage(output=100_000)
        self.write_transcript([
            message("claude-opus-5-5", dict(plain, iterations=[dict(plain, type="message")]), "m1",
                    at="2026-01-01T00:10:00.000Z"),
            advised("claude-opus-5-5", usage(output=100_000), "claude-fable-5-2",
                    usage(input=500_000, output=50_000), "m2", at="2026-01-01T00:40:00.000Z"),
        ])
        run = {"phases": [{"n": 0, "name": "Frame"}, {"n": 1, "name": "Brainstorm"}]}
        events = [{"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"},
                  {"ts": "2026-01-01T00:30:00.000Z", "session": SESSION, "phase": 0, "event": "done"},
                  {"ts": "2026-01-01T00:30:00.000Z", "session": SESSION, "phase": 1, "event": "start"},
                  {"ts": PHASE_END, "session": SESSION, "phase": 1, "event": "done"}]
        pipeline.compute_usage(run, events, {})
        # Phase 0: 0.1 * 20 = 2.00, the price of its message alone. Phase 1: 2.00 + 6.00.
        self.assertAlmostEqual(run["phases"][0]["telemetry"]["cost_usd"],
                               round(pipeline.price_message("claude-opus-5-5", plain), 2))
        self.assertAlmostEqual(run["phases"][0]["telemetry"]["cost_usd"], 2.00, places=2)
        self.assertAlmostEqual(run["phases"][1]["telemetry"]["cost_usd"], 8.00, places=2)
        self.assertAlmostEqual(run["telemetry"]["cost_usd"], 10.00, places=2)

    def test_an_advisor_call_takes_its_own_model_s_calibrated_rate(self):
        line = advised("claude-opus-5-5", usage(output=100_000), "claude-fable-5-2",
                       usage(input=500_000, output=50_000), "m1")
        # Opus $10 and fable $20 per 1,000,000 weighted. Carrier: 500,000 weighted
        # = 5.00. Advisor: 500,000 + 5 * 50,000 = 750,000 weighted = 15.00 (at
        # fable's list 6.00, at opus's rate 7.50).
        self.write_transcript([line, cost_state(dict(calibrated("claude-opus-5-5", 10.0),
                                                     **calibrated("claude-fable-5-2[1m]", 20.0)))])
        self.assertAlmostEqual(self.usage_of_one_phase()["phases"][0]["telemetry"]["cost_usd"], 20.00, places=2)
        # With no rate for fable, the advisor is priced at fable's list: 5.00 + 6.00.
        self.write_transcript([line, cost_state(calibrated("claude-opus-5-5", 10.0))])
        self.assertAlmostEqual(self.usage_of_one_phase()["phases"][0]["telemetry"]["cost_usd"], 11.00, places=2)

    def assert_unknown(self, run, named):
        for where, t in (("run", run["telemetry"]), ("phase", run["phases"][0]["telemetry"])):
            with self.subTest(where):
                self.assertFalse(t["cost_known"])
                self.assertIsNone(t["cost_usd"])
        self.assertIn(named, run["telemetry"]["cost_note"])
        self.assertEqual(pipeline.beat_totals(run)[1], None)

    def test_an_unpriced_advisor_model_makes_the_cost_unknown(self):
        self.write_transcript([advised("claude-opus-5-5", usage(output=100_000), "claude-mystery-9",
                                       usage(input=1_000), "m1")])
        self.assert_unknown(self.usage_of_one_phase(), "claude-mystery-9")

    def test_an_unpriced_advisor_model_in_a_subagent_makes_the_cost_unknown(self):
        self.write_transcript([message("claude-opus-5-5", usage(output=10_000), "main-1")])
        self.write_subagent("a1", [advised("claude-sonnet-5-5", usage(output=100), "claude-mystery-9",
                                           usage(input=1_000), "s1")])
        run = self.usage_of_one_phase()
        self.assert_unknown(run, "claude-mystery-9")
        [row] = run["telemetry"]["agent_rows"]
        self.assertIsNone(row["cost_usd"])

    def test_an_advisor_call_that_names_no_model_makes_the_cost_unknown(self):
        use = usage(output=100_000)
        self.write_transcript([message("claude-opus-5-5", dict(use, iterations=[
            dict(use, type="message"), dict(usage(input=1_000), type="advisor_message")]), "m1")])
        self.assert_unknown(self.usage_of_one_phase(), "an unnamed model")

    def test_an_advisor_call_takes_the_desk_s_price_for_its_model(self):
        """ALYDAS-1077, Gate 8: an advisor on a model only the desk prices is
        priced by the desk, as a message on it would be (S13). Carrier at list,
        0.1 * 20 = 2.00; advisor at the desk's figures for claude-mystery-9, 1.50."""
        self.write_transcript([advised("claude-opus-5-5", usage(output=100_000), "claude-mystery-9",
                                       usage(input=1_000, output=100_000), "m1")])
        t = self.usage_of_one_phase(desk={})["telemetry"]
        self.assertFalse(t["cost_known"])
        t = self.usage_of_one_phase(desk={"claude-mystery-9": tuple(DESK_MYSTERY)})["telemetry"]
        self.assertTrue(t["cost_known"], t.get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], 3.50, places=2)

    def test_a_phase_with_no_advisor_call_costs_its_messages_alone(self):
        """ALYDAS-1077, criterion 2: in the main session and in a subagent, a
        message with no `iterations` and one whose iterations name no advisor
        each cost what `price_message` gives for its top-level usage."""
        bare, listed = usage(input=200_000, output=30_000), usage(output=70_000)
        self.write_transcript([
            message("claude-opus-5-5", bare, "m1"),
            message("claude-opus-5-5", dict(listed, iterations=[dict(listed, type="message")]), "m2"),
        ])
        self.write_subagent("a1", [
            message("claude-sonnet-5-5", bare, "s1"),
            message("claude-sonnet-5-5", dict(listed, iterations=[dict(listed, type="message")]), "s2"),
        ])
        expected = sum(pipeline.price_message(m, u) for m in ("claude-opus-5-5", "claude-sonnet-5-5")
                       for u in (bare, listed))
        run = self.usage_of_one_phase()
        t = run["phases"][0]["telemetry"]
        self.assertTrue(t["cost_known"], run["telemetry"].get("cost_note"))
        self.assertAlmostEqual(t["cost_usd"], round(expected, 2), places=2)
        [row] = t["agent_list"]
        self.assertAlmostEqual(row["cost_usd"], round(sum(pipeline.price_message("claude-sonnet-5-5", u)
                                                          for u in (bare, listed)), 2), places=2)


if __name__ == "__main__":
    unittest.main()
