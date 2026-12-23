#!/usr/bin/env python3
"""ALYDAS-1029, S1 (criteria 2 and 7). The steps-ticked-together rule (I3),
the board's mark for a phase whose steps were all ticked at the end, and the
board header's model and wrong-model sentence (I4).

The board is drawn by its own script in node (`render_board_in_node`), so
what is asserted is what a person sees, not the JSON in the page.

  python3 -m unittest test_steps_at -v

Python 3.9+, stdlib only.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline  # noqa: E402

from test_heartbeat import render_board_in_node  # noqa: E402

MARK = "Steps ticked together at the end"


def steps(*times, state="done"):
    return [{"text": f"step {i}", "state": state, "sub": "why" if state == "dropped" else "", **({"at": t} if t else {})}
            for i, t in enumerate(times, start=1)]


def at(second, minute=0):
    return f"2026-12-21T10:{minute:02d}:{second:02d}.000Z"


class TickedTogetherCase(unittest.TestCase):
    def test_four_steps_within_six_seconds_were_ticked_together(self):
        self.assertTrue(pipeline.ticked_together(steps(at(0), at(2), at(4), at(6))))

    def test_steps_minutes_apart_were_not(self):
        self.assertFalse(pipeline.ticked_together(steps(at(0), at(0, 3), at(0, 7), at(0, 12))))

    def test_a_step_without_its_time_makes_it_false(self):
        self.assertFalse(pipeline.ticked_together(steps(at(0), None, at(4), at(6))))

    def test_the_edges_of_the_rule(self):
        self.assertTrue(pipeline.ticked_together(steps(at(0), at(10), at(15))), "15 seconds apart counts")
        self.assertFalse(pipeline.ticked_together(steps(at(0), at(10), at(16))), "16 seconds does not")
        self.assertFalse(pipeline.ticked_together(steps(at(0), at(1))), "two steps are too few")
        self.assertTrue(pipeline.ticked_together(steps(at(0), at(1)) + steps(at(2), state="dropped")),
                        "a dropped step counts beside done ones")
        doing = steps(at(0), at(1), at(2))
        doing[2]["state"] = "doing"
        self.assertFalse(pipeline.ticked_together(doing), "a step still doing is not ticked")
        self.assertFalse(pipeline.ticked_together([]))


class BoardCase(unittest.TestCase):
    def a_run(self, **extra):
        phases = []
        for n, key, name, kind in pipeline.PHASES:
            phases.append({"n": n, "key": key, "name": name, "kind": kind, "status": "pending",
                           "started": "", "ended": "", "summary": "", "decided": [], "measured": [], "wrong": [],
                           "overruled": [], "produced": [], "steps": []})
        phases[0].update(status="done", steps=steps(at(0), at(2), at(4), at(6)))
        phases[1].update(status="done", steps=steps(at(0), at(0, 3), at(0, 7), at(0, 12)))
        phases[2].update(status="active", steps=steps(at(0), at(1), at(2)) + [{"text": "last", "state": "doing", "sub": ""}])
        run = {"slug": "scratch", "title": "Scratch", "goal": "A scratch run.", "date": "2026-12-21",
               "branch": "b", "phases": phases, "telemetry": {}}
        run.update(extra)
        return render_board_in_node(self, pipeline.render(run))

    def test_the_mark_is_drawn_only_under_a_phase_whose_steps_were_ticked_together(self):
        drawn = self.a_run()
        self.assertIn(MARK, drawn["panels"]["p0"])
        self.assertNotIn(MARK, drawn["panels"]["p1"])
        self.assertNotIn(MARK, drawn["panels"]["p2"])

    def test_the_header_names_the_model_and_says_when_it_was_not_the_one_chosen(self):
        drawn = self.a_run(model="claude-sonnet-5-5", chosen_model="claude-opus-5-5")
        self.assertIn("Sonnet 5.5", drawn["strip"])
        self.assertIn("It ran on Sonnet 5.5, not Opus 5.5 as chosen.", drawn["head"])

    def test_the_header_says_nothing_more_when_the_model_was_the_one_chosen(self):
        drawn = self.a_run(model="claude-opus-5-5", chosen_model="claude-opus-5-5[1m]")
        self.assertIn("Opus 5.5", drawn["strip"])
        self.assertNotIn("as chosen", drawn["head"])
        drawn = self.a_run(model="claude-opus-5-5")
        self.assertNotIn("as chosen", drawn["head"])

    def test_a_run_with_no_model_has_no_model_tile(self):
        self.assertNotIn("Model", self.a_run()["strip"])


if __name__ == "__main__":
    unittest.main()
