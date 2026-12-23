#!/usr/bin/env python3
"""ALYDAS-1029, S1 (criterion 6). On a machine, a Phase 2 or Gate 7 render
says where it was taken: `note --render desk|elsewhere`. `hold 2` and `hold 7`
refuse a phase that recorded none, and a render taken elsewhere is named in
the question the person is asked.

  python3 -m unittest test_render -v

Python 3.9+, stdlib only.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline  # noqa: E402

from test_heartbeat import HoldHelpers, RUN_START_VARIABLE, ScratchRunCase  # noqa: E402

MACHINE = {RUN_START_VARIABLE: "start-1"}
DIFFERS = "static HTML, no desk shell, fallback fonts"


class RenderCase(HoldHelpers, ScratchRunCase):
    def raised(self, desk):
        return [json.loads(r["raw"]) for r in self.of(desk, "POST", "/api/asks")]

    def hold_once(self, env, *extra, answer=True):
        """One hold of Phase 2: answered Approve when it raised, else its exit."""
        with self.asking_desk() as desk:
            proc = self.start_hold(dict(self.desk_env(desk), **env), *extra)
            if answer:
                self.reads_back(desk)
                desk.answer("GET", "/api/asks", 200, self.answered("approve", "Approved"))
            code, out, err = self.finish(proc)
        return desk, code, out, err

    def test_on_a_machine_hold_2_with_no_render_recorded_is_refused(self):
        self.phase_2_ready()
        desk, code, out, err = self.hold_once(MACHINE, answer=False)
        self.assertEqual(code, 2, out + err)
        self.assertIn("note scratch 2 --render desk", err)
        self.assertEqual(self.raised(desk), [], "a refused hold asked on the desk")
        self.assertEqual(self.board()["phases"][2]["status"], "active")
        self.assertNotIn("hold", self.board()["phases"][2])

    def test_gate_7_is_refused_the_same_and_other_phases_are_not(self):
        on_machine = lambda n, p: pipeline.render_refusal("scratch", n, p, machine=True, resuming=False)
        self.assertIsNotNone(on_machine(7, {}))
        self.assertIsNotNone(on_machine(2, {}))
        self.assertIsNone(on_machine(3, {}))
        self.assertIsNone(on_machine(8, {}))
        self.assertIsNone(on_machine(7, {"render": {"where": "desk"}}))
        self.assertIsNone(pipeline.render_refusal("scratch", 2, {}, machine=False, resuming=False))

    def test_on_a_machine_a_render_in_the_desk_holds_with_the_question_as_asked(self):
        self.phase_2_ready()
        out = self.run_pipeline("note", "scratch", "2", "--render", "desk")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.board()["phases"][2]["render"], {"where": "desk"})
        desk, code, out, err = self.hold_once(MACHINE, "--question", "Pick a layout?")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.raised(desk)[0]["question"], "Pick a layout?")

    def test_a_render_elsewhere_is_named_in_the_question(self):
        self.phase_2_ready()
        out = self.run_pipeline("note", "scratch", "2", "--render", "elsewhere", "--render-differs", DIFFERS)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.board()["phases"][2]["render"], {"where": "elsewhere", "differs": DIFFERS})
        desk, code, out, err = self.hold_once(MACHINE, "--question", "Pick a layout?")
        self.assertEqual(code, 0, out + err)
        asked = self.raised(desk)[0]["question"]
        self.assertEqual(asked, f"Pick a layout? Rendered outside the desk: {DIFFERS}")
        self.assertEqual(self.board()["phases"][2]["hold"]["question"], asked)

    def test_a_question_at_its_limit_keeps_the_whole_appendix(self):
        self.phase_2_ready()
        self.assertEqual(self.run_pipeline("note", "scratch", "2", "--render", "elsewhere",
                                           "--render-differs", DIFFERS).returncode, 0)
        desk, code, out, err = self.hold_once({}, "--question", "Q" * pipeline.ASK_QUESTION_MAX)
        self.assertEqual(code, 0, out + err)
        asked = self.raised(desk)[0]["question"]
        self.assertLessEqual(len(asked), pipeline.ASK_QUESTION_MAX)
        self.assertTrue(asked.endswith(f" Rendered outside the desk: {DIFFERS}"), asked)

    def test_note_refuses_elsewhere_without_what_differs_and_a_long_or_misplaced_differs(self):
        self.phase_2_ready()
        before = self.board()
        for args in (("--render", "elsewhere"),
                     ("--render", "desk", "--render-differs", DIFFERS),
                     ("--render-differs", DIFFERS),
                     ("--render", "elsewhere", "--render-differs", "x" * (pipeline.RENDER_DIFFERS_MAX + 1))):
            with self.subTest(args=args):
                out = self.run_pipeline("note", "scratch", "2", *args)
                self.assertNotEqual(out.returncode, 0, out.stdout)
                self.assertEqual(self.board()["phases"][2].get("render"), before["phases"][2].get("render"))

    def test_off_a_machine_no_render_is_required(self):
        self.phase_2_ready()
        desk, code, out, err = self.hold_once({})
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.raised(desk)), 1)

    def test_a_hold_resumed_on_its_recorded_ask_is_not_refused(self):
        """A run held before renders were recorded resumes on its Ask."""
        self.phase_2_ready()
        with self.asking_desk() as desk:
            desk.answer("GET", "/api/asks", 401, {"error": "no"})
            code, out, err = self.finish(self.start_hold(self.desk_env(desk)))
        self.assertEqual(code, 5, out + err)
        self.assertNotIn("render", self.board()["phases"][2])
        desk, code, out, err = self.hold_once(MACHINE)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.raised(desk), [])
        self.assertEqual(self.board()["phases"][2]["status"], "done")


if __name__ == "__main__":
    unittest.main()
