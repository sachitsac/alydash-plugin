#!/usr/bin/env python3
"""ALYDAS-1029, Gate 6 (the skill side). Each case below was written against a
mutant of pipeline.py that every earlier test let through, run red against
that mutant and green once it was reverted. The mutant is named in each
docstring as K<n> of
docs/superpowers/measurements/2026-12-22-alydas-1029-sandboxed-model-residuals-skill.md
in the desk repo.

  python3 -m unittest test_gate6_1029 -v

Python 3.9+, stdlib only.
"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline  # noqa: E402

from test_cost import (CostFixtures, PHASE_END, PHASE_START, SESSION, advised, cost_state,  # noqa: E402
                       message, usage)
from test_heartbeat import HoldHelpers, RUN_START_VARIABLE, ScratchRunCase, pipeline_module  # noqa: E402

MACHINE = {RUN_START_VARIABLE: "start-1"}
DIFFERS = "static HTML, no desk shell, fallback fonts"


class PricesEdgeCase(CostFixtures):
    """Criterion 3: Haiku 5.5's long tier, as I1 gives it."""

    def test_the_long_tier_is_the_plans_row_and_each_column_prices_its_own_kind(self):
        """K9. The long row's five prices, one token kind at a time, over
        100,000 of prompt (200,000 of the kind itself, or 100,001 of input
        beside the output)."""
        self.assertEqual(pipeline.LONG_PRICES, {"claude-haiku-5-5": (100000, (0.50, 0.625, 1.00, 0.05, 2.50))})
        at = lambda u: pipeline.price_message("claude-haiku-5-5", u)
        self.assertAlmostEqual(at(usage(input=200_000)), 0.2 * 0.50)
        self.assertAlmostEqual(at(usage(write_5m=200_000)), 0.2 * 0.625)
        self.assertAlmostEqual(at(usage(write_1h=200_000)), 0.2 * 1.00)
        self.assertAlmostEqual(at(usage(input=1, read=200_000)), 0.000001 * 0.50 + 0.2 * 0.05)
        self.assertAlmostEqual(at(usage(input=100_001, output=100_000)), 0.100001 * 0.50 + 0.1 * 2.50)

    def test_a_dated_or_1m_haiku_5_5_id_takes_its_base_s_long_tier(self):
        """K8. A message names its model the way Claude Code reports it; the
        tier is looked up under the base id, as the price is."""
        for model in ("claude-haiku-5-5-20261201", "claude-haiku-5-5[1m]"):
            with self.subTest(model=model):
                self.assertAlmostEqual(pipeline.price_message(model, usage(input=100_001)), 0.100001 * 0.50)
                self.assertAlmostEqual(pipeline.price_message(model, usage(input=100_000)), 0.1 * 0.10)

    def test_a_calibrated_haiku_5_5_rate_does_not_price_a_short_message_either(self):
        """K7. The rate is one average over both tiers, so it is wrong for a
        short message too: a model with a long tier is never priced at it."""
        self.write_transcript([
            message("claude-haiku-5-5", usage(input=100_000), "h1"),
            # $10 per 1,000,000 weighted: the message would be $1.00 calibrated.
            cost_state({"claude-haiku-5-5": {"inputTokens": 1_000_000, "outputTokens": 0,
                                              "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                                              "costUSD": 10.0}}),
        ])
        # 0.1 * 0.10 = 0.01, the low tier at list
        self.assertAlmostEqual(self.usage_of_one_phase()["phases"][0]["telemetry"]["cost_usd"], 0.01, places=2)


class ModelEdgeCase(CostFixtures):
    """Criterion 2: the model the session used, and the one chosen."""

    def two_phases(self, first, second):
        run = {"phases": [{"n": 0, "name": "Frame"}, {"n": 1, "name": "Brainstorm"}]}
        self.write_transcript([message(first, usage(output=10), "m1", at="2026-01-01T00:01:00.000Z"),
                               message(second, usage(output=10), "m2", at="2026-01-01T00:40:00.000Z")])
        events = [{"ts": PHASE_START, "session": SESSION, "phase": 0, "event": "start"},
                  {"ts": "2026-01-01T00:30:00.000Z", "session": SESSION, "phase": 0, "event": "done"},
                  {"ts": "2026-01-01T00:31:00.000Z", "session": SESSION, "phase": 1, "event": "start"},
                  {"ts": PHASE_END, "session": SESSION, "phase": 1, "event": "done"}]
        return run, events

    def test_the_run_s_model_is_the_latest_phase_s(self):
        """K24. I2: the latest non-null phase model, not the first."""
        run, events = self.two_phases("claude-sonnet-5-5", "claude-opus-5-5")
        pipeline.compute_usage(run, events, {})
        self.assertEqual([p["telemetry"]["model"] for p in run["phases"]], ["claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual(run["model"], "claude-opus-5-5")

    def test_a_chosen_model_set_again_replaces_the_one_on_the_ledger(self):
        """K22. ALYDASH_RUN_MODEL, when set, is the chosen model; the ledger's
        is kept only when it is unset (a model changed between a hold and its
        resume is the new one)."""
        run, events = self.two_phases("claude-opus-5-5", "claude-opus-5-5")
        run["chosen_model"] = "claude-opus-5-5"
        os.environ["ALYDASH_RUN_MODEL"] = "claude-sonnet-5-5"
        pipeline.compute_usage(run, events, {})
        self.assertEqual(run["chosen_model"], "claude-sonnet-5-5")

    def test_a_tie_on_output_goes_to_the_model_seen_first(self):
        """K25. pick_main_model's declared tie rule."""
        self.assertEqual(pipeline.pick_main_model({"claude-opus-5-5": 5, "claude-sonnet-5-5": 5}), "claude-opus-5-5")
        self.assertEqual(pipeline.pick_main_model({"claude-sonnet-5-5": 5, "claude-opus-5-5": 5}), "claude-sonnet-5-5")

    def test_an_advisor_called_from_a_subagent_is_listed_as_the_advisor(self):
        """K26. The advisor's model is read from subagent messages as well as
        the main session's."""
        self.write_transcript([message("claude-opus-5-5", usage(output=1_000), "m1")])
        self.write_subagent("a1", [advised("claude-sonnet-5-5", usage(output=10), "claude-fable-5-2",
                                           usage(input=1_000, output=100), "s1")])
        t = self.usage_of_one_phase()["phases"][0]["telemetry"]
        self.assertIn({"model": "claude-fable-5-2", "role": "advisor"}, t["models"])

    def test_a_phase_lists_at_most_8_models(self):
        """K38. I2: `telemetry.models` holds at most 8, on the ledger too, not
        only on the beat."""
        listed = pipeline.phase_models({f"claude-m-{i}": i for i in range(6)},
                                       [f"claude-s-{i}" for i in range(6)], ["claude-a-0"])
        self.assertEqual(len(listed), 8)
        self.assertEqual(listed[0], {"model": "claude-m-5", "role": "main"})


class ChosenBeatCase(ScratchRunCase):
    def test_the_beat_s_chosen_model_is_the_chosen_one_when_the_session_ran_on_another(self):
        """K21. The beat's chosenModel is the ledger's chosen_model, not its model."""
        self.init_scratch()
        import json
        with open(os.path.join(self.root, "boards", "2026-09-13-scratch.json")) as f:
            run = json.load(f)
        run["model"] = "claude-sonnet-5-5"
        run["chosen_model"] = "claude-opus-5-5"
        body = pipeline_module().beat_body(run, 1, "start", False)
        self.assertEqual((body["model"], body["chosenModel"]), ("claude-sonnet-5-5", "claude-opus-5-5"))


class TickEdgeCase(ScratchRunCase):
    def board(self):
        import json
        with open(os.path.join(self.root, "boards", "2026-09-13-scratch.json")) as f:
            return json.load(f)

    def test_a_step_ticked_done_again_keeps_its_first_time(self):
        """K17. I2: `at` is written when the step turns done or dropped, and
        never rewritten."""
        self.init_scratch()
        self.assertEqual(self.run_pipeline("phase", "scratch", "0", "start").returncode, 0)
        self.assertEqual(self.run_pipeline("step", "scratch", "0", "2", "done").returncode, 0)
        first = self.board()["phases"][0]["steps"][1]["at"]
        time.sleep(0.05)
        self.assertEqual(self.run_pipeline("step", "scratch", "0", "2", "done").returncode, 0)
        self.assertEqual(self.board()["phases"][0]["steps"][1]["at"], first)

    def test_steps_a_day_apart_were_not_ticked_together(self):
        """K20. The spread is the whole time between the ticks, days included."""
        steps = [{"text": f"s{i}", "state": "done", "sub": "", "at": t} for i, t in enumerate(
            ("2026-12-21T10:00:00.000Z", "2026-12-21T10:00:05.000Z", "2026-12-22T10:00:05.000Z"))]
        self.assertFalse(pipeline.ticked_together(steps))
        # Whole time, fractions included: 15.4 s is over 15.
        steps = [{"text": f"s{i}", "state": "done", "sub": "", "at": t} for i, t in enumerate(
            ("2026-12-21T10:00:00.000Z", "2026-12-21T10:00:01.000Z", "2026-12-21T10:00:15.400Z"))]
        self.assertFalse(pipeline.ticked_together(steps))


class RenderEdgeCase(HoldHelpers, ScratchRunCase):
    """Criterion 6 and the hold record (criterion 4)."""

    def raised(self, desk):
        import json
        return [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]

    def test_render_differs_takes_120_characters_and_refuses_121(self):
        """K13, K14. The cap is 120, both sides of it."""
        self.phase_2_ready()
        ok = self.run_pipeline("note", "scratch", "2", "--render", "elsewhere", "--render-differs", "x" * 120)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.board()["phases"][2]["render"]["differs"], "x" * 120)
        over = self.run_pipeline("note", "scratch", "2", "--render", "elsewhere", "--render-differs", "y" * 121)
        self.assertNotEqual(over.returncode, 0, over.stdout)
        self.assertEqual(self.board()["phases"][2]["render"]["differs"], "x" * 120)

    def test_the_default_question_also_names_a_render_taken_elsewhere(self):
        """K40. The runner and most holds give no --question; the appendix is
        still on the question asked."""
        self.phase_2_ready()
        self.assertEqual(self.run_pipeline("note", "scratch", "2", "--render", "elsewhere",
                                           "--render-differs", DIFFERS).returncode, 0)
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **MACHINE))
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.raised(desk)[0]["question"].endswith(f" Rendered outside the desk: {DIFFERS}"),
                        self.raised(desk)[0]["question"])

    def test_on_a_machine_a_held_phase_with_no_ask_recorded_is_still_refused_without_a_render(self):
        """K15. Only a hold resuming the Ask it recorded is excused: a phase
        blocked with no Ask (the desk was down) asks afresh, so it needs a render."""
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("POST", "/api/asks", 500, {"error": "down"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk)))
        self.assertEqual(code, 4, out + err)
        self.assertIsNone(self.board()["phases"][2]["hold"]["ask"])
        with self.asking_desk() as desk:
            desk.answer("GET", "/api/asks", 401, {"error": "no"})
            code, out, err = self.finish(self.start_hold(dict(self.desk_env(desk), **MACHINE)))
            asked = self.raised(desk)
        self.assertEqual(code, 2, out + err)
        self.assertEqual(asked, [], "a hold that needed a render asked on the desk")

    def test_a_new_ask_after_one_the_desk_refused_keeps_the_new_question(self):
        """K3. The question kept on a resume is the one the same Ask asked; a
        new Ask's question replaces one that was never asked on the desk."""
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("POST", "/api/asks", 500, {"error": "down"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk), "--question", "First wording?"))
        self.assertEqual(code, 4, out + err)
        with self.asking_desk() as desk:
            proc = self.start_hold(self.desk_env(desk), "--question", "Pick a layout?")
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.raised(desk)[0]["question"], "Pick a layout?")
        self.assertEqual(self.board()["phases"][2]["hold"]["question"], "Pick a layout?")


class HoldOnOriginCase(HoldHelpers, ScratchRunCase):
    """Criterion 4: git alone tells working, held and paused apart, so what
    origin's branch head says is what is asserted."""

    BRANCH = "feature/alydas-135-s6"
    LEDGER = "docs/boards/2026-09-13-scratch.json"
    EVENTS = "docs/boards/2026-09-13-scratch.events.jsonl"

    def on_origin(self, path):
        import subprocess
        out = subprocess.run(["git", "-C", self.origin, "show", f"{self.BRANCH}:{path}"], capture_output=True, text=True)
        return out.stdout if out.returncode == 0 else None

    def origin_head(self):
        import subprocess
        return subprocess.run(["git", "-C", self.origin, "rev-parse", self.BRANCH], capture_output=True,
                              text=True).stdout.strip()

    def test_a_send_back_is_committed_and_pushed_so_origin_stops_saying_held(self):
        """K1. The lead's ruling: the answered close commits on a send-back too."""
        import json
        self.phase_2_ready()
        with self.asking_desk() as desk:
            proc = self.start_hold(self.desk_env(desk))
            self.reads_back(desk)
            desk.answer("GET", "/api/asks", 200, self.answered("send-back", "Decided", "Show C at 390 wide."))
            code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore(scratch): phase 2 answered on the desk")
        self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))
        self.assertEqual(json.loads(self.on_origin(self.LEDGER))["phases"][2]["status"], "active")

    def test_a_resume_reaches_origin_after_a_pause(self):
        """K2. Each of the two lines is on origin's branch head, not only the first."""
        import json
        self.phase_2_ready()
        for kind in ("paused", "resumed"):
            with self.subTest(kind=kind):
                out = self.run_pipeline("log", "scratch", f"machine {kind}", "--kind", kind, "--commit")
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(self.origin_head(), self.git("rev-parse", "HEAD"))
                last = json.loads(self.on_origin(self.EVENTS).splitlines()[-1])
                self.assertEqual(last["event"], kind)

    def test_the_hold_beats_at_once_naming_its_commit(self):
        """K4. I7 order, step 8: the beat after the hold's commit names that
        commit, before the wait. With the real intervals (a beat every 20 s),
        it is the only beat in the first seconds after the Ask."""
        import json
        self.phase_2_ready()
        with self.asking_desk() as desk:
            env = self.desk_env(desk)
            env.pop("PIPELINE_HOLD_INTERVAL")
            proc = self.start_hold(env)
            self.wait_for("the Ask", lambda: self.of(desk, "POST", "/api/asks"))
            held = lambda: self.git("log", "--format=%H", "--grep", "hold at phase 2", "-1")
            named = lambda: [b for b in (json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/sessions/heartbeat"))
                             if held() and b.get("commit") == held()]
            deadline = time.monotonic() + 8
            while not named() and time.monotonic() < deadline:
                time.sleep(0.1)
            found = named()
            proc.kill()
            proc.communicate()
        self.assertTrue(found, "no beat named the hold's commit within 8 s of the Ask")


class TickSitesCase(HoldHelpers, ScratchRunCase):
    def test_every_way_a_step_is_closed_stamps_its_time(self):
        """K18, K19. A step closed by another step being started, and the step
        a hold closes, both carry `at`, as one ticked by hand does."""
        self.init_scratch()
        self.assertEqual(self.run_pipeline("phase", "scratch", "0", "start").returncode, 0)
        # Step 1 is doing at the start; starting step 2 closes it.
        self.assertEqual(self.run_pipeline("step", "scratch", "0", "2", "doing").returncode, 0)
        closed = self.board()["phases"][0]["steps"][0]
        self.assertEqual(closed["state"], "done")
        self.assertRegex(closed.get("at") or "", r"^\d{4}-\d\d-\d\dT")

    def test_the_step_a_hold_closes_carries_its_time(self):
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("POST", "/api/asks", 500, {"error": "down"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk)))
        self.assertEqual(code, 4, out + err)
        closed = [s for s in self.board()["phases"][2]["steps"] if s.get("state") == "done"]
        self.assertTrue(closed)
        for step in closed:
            self.assertRegex(step.get("at") or "", r"^\d{4}-\d\d-\d\dT", step)


class DocsPlaceCase(unittest.TestCase):
    def test_d8_sits_where_an_agent_reads_how_to_log_rulings(self):
        """K29. Criterion 8: the sentence is in the paragraph that says to log
        the user's rulings yourself, under "The ledger drives everything", not
        anywhere in the file."""
        from test_docs import read
        text = read("SKILL.md")
        section = text.split("\n## The ledger drives everything\n", 1)[1].split("\n## ", 1)[0]
        paragraph = next(p for p in section.split("\n\n") if "Log the user's rulings and escalations yourself" in p)
        self.assertIn("A ruling taken outside a hold, in chat or on an Ask, is logged with `log --kind decision` "
                      "even when the design doc records it: the run log is what the desk shows.",
                      " ".join(paragraph.split()))
        self.assertNotIn("<!--", paragraph)


from test_review import ReviewCase, a_review  # noqa: E402


class ReviewSiblingCase(ReviewCase):
    def test_a_sibling_run_s_board_whose_name_starts_like_this_one_makes_it_stale(self):
        """K27. This run's three board files by name, not any file whose name
        begins with `<date>-<slug>` (a run named `scratch-2` is another run)."""
        self.ready()
        self.assertEqual(self.record(a_review()).returncode, 0)
        self.write(os.path.join("docs", "boards", "2026-09-13-scratch-2.json"), "{}\n")
        self.git("add", "docs/boards/2026-09-13-scratch-2.json")
        self.git("commit", "-q", "-m", "a sibling run's board")
        self.assertRefused(self.close())

    def test_a_reviewed_commit_amended_to_add_the_board_is_stale(self):
        """K28. A record whose commit is no longer an ancestor of HEAD (history
        rewritten under it) is stale even when the trees differ only in the board."""
        self.ready()
        self.assertEqual(self.record(a_review()).returncode, 0)
        reviewed = self.recorded()["head"]
        self.assertEqual(self.git("rev-parse", "HEAD"), reviewed)
        self.git("add", "docs/boards")
        self.git("commit", "-q", "--amend", "--no-edit")
        self.assertNotEqual(self.git("rev-parse", "HEAD"), reviewed)
        self.assertRefused(self.close(), f"the review was recorded at {reviewed[:12]}")


class BoardModelTileCase(unittest.TestCase):
    """Criterion 2 on the board: the Model tile."""

    def drawn(self, **extra):
        import test_steps_at
        return test_steps_at.BoardCase.a_run(self, **extra)

    def test_a_run_with_a_model_and_no_chosen_one_still_shows_the_tile(self):
        """K45. A run started on a laptop has no chosen model; the tile names
        the model all the same, as the main session's."""
        strip = self.drawn(model="claude-opus-5-5")["strip"]
        self.assertIn("Opus 5.5", strip)
        self.assertIn("the main session\u2019s", strip)

    def test_the_tile_says_when_the_model_was_not_the_one_chosen(self):
        """K46. The tile's own line, beside the header's sentence."""
        strip = self.drawn(model="claude-sonnet-5-5", chosen_model="claude-opus-5-5")["strip"]
        self.assertIn("not the one chosen", strip)
        self.assertIn("the main session\u2019s", self.drawn(model="claude-opus-5-5", chosen_model="claude-opus-5-5")["strip"])


if __name__ == "__main__":
    unittest.main()
