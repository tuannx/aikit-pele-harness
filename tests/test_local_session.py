# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline tests for the Docker-free session and the beam-mini grader (no API key needed)."""
import asyncio
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tasks", "beam-mini"))

import local_session  # noqa: E402
import grader  # noqa: E402
import verify  # noqa: E402


class LocalSessionTests(unittest.TestCase):

  def test_exec_read_write(self):
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d, quiet=True)
      run = asyncio.run
      self.assertEqual(run(s.write_file("output/a.txt", "hi")), 2)
      r = run(s.exec("cat output/a.txt; echo err >&2; exit 3"))
      self.assertEqual((r["exit_code"], r["output"]), (3, "hierr\n"))
      self.assertEqual(run(s.read_file("output/a.txt")), b"hi")
      self.assertTrue(run(s.exec("sleep 5", timeout_sec=1))["timed_out"])

  def test_verify_layer_runs_against_local_session(self):
    with tempfile.TemporaryDirectory() as d:
      text = open(os.path.join(ROOT, "tasks", "beam-mini", "instruction.md")).read().replace("{workdir}", d)
      spec = verify.spec_from_instruction(text, d)
      s = local_session.LocalSession(text, d, quiet=True)
      gaps = asyncio.run(verify.check(s, spec))
      self.assertTrue(any("results.json" in g for g in gaps), gaps)
      os.makedirs(os.path.join(d, "output"))
      for n in ("results.json", "report.md"):
        open(os.path.join(d, "output", n), "w").write("{}")
      self.assertEqual(asyncio.run(verify.check(s, spec)), [])


  def test_defaults_pin_the_session_contract(self):
    """Kills default-arg, deadline-arithmetic and counter-seed mutants."""
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("instr", d)
      self.assertIs(s.quiet, False)
      self.assertEqual(s.instruction, "instr")
      self.assertEqual(s.workdir, os.path.abspath(d))
      self.assertEqual(s.limits, {"agent_timeout_sec": 1200})
      self.assertEqual(s.mcp_servers, [])
      self.assertEqual(s.final_message, "")
      self.assertEqual(s.events, [])
      self.assertEqual(s.tokens,
                       {"input": 0, "output": 0, "cached": 0, "calls": 0})
      left = s.time_left()
      self.assertIsNotNone(left)
      self.assertGreater(left, 0.0)
      self.assertLessEqual(left, 1200.0)
      # A zero budget means "no deadline" rather than a deadline in the past.
      self.assertIsNone(local_session.LocalSession("i", d, timeout_sec=0).time_left())

  def test_log_prints_only_when_not_quiet(self):
    """Kills the quiet=False -> True default mutant."""
    import contextlib
    import io
    with tempfile.TemporaryDirectory() as d:
      loud = local_session.LocalSession("x", d)
      buf = io.StringIO()
      with contextlib.redirect_stdout(buf):
        asyncio.run(loud.log("hello"))
      self.assertIn("[harness] hello", buf.getvalue())
      self.assertEqual(loud.events, [("log", "hello")])
      quiet = local_session.LocalSession("x", d, quiet=True)
      buf2 = io.StringIO()
      with contextlib.redirect_stdout(buf2):
        asyncio.run(quiet.log("hello"))
      self.assertEqual(buf2.getvalue(), "")
      self.assertEqual(quiet.events, [("log", "hello")])

  def test_truncation_boundary_is_strictly_greater_than_max_output(self):
    """Kills the len(text) > MAX_OUTPUT -> >= mutant."""
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d, quiet=True)
      old = local_session.MAX_OUTPUT
      local_session.MAX_OUTPUT = 5
      try:
        exact = asyncio.run(s.exec("printf abcde"))
        self.assertEqual(exact["output"], "abcde")
        self.assertIs(exact["truncated"], False)
        over = asyncio.run(s.exec("printf abcdef"))
        self.assertEqual(over["output"], "abcde")
        self.assertIs(over["truncated"], True)
      finally:
        local_session.MAX_OUTPUT = old


class GraderTests(unittest.TestCase):

  def test_reference_solution_scores_one(self):
    ref = grader.reference()
    with tempfile.TemporaryDirectory() as d:
      os.makedirs(os.path.join(d, "output"))
      json.dump(ref, open(os.path.join(d, "output", "results.json"), "w"))
      open(os.path.join(d, "output", "report.md"), "w").write("x" * 300)
      self.assertEqual(grader.grade(d)["score"], 1.0)

  def test_hand_checked_reactions(self):
    ref = grader.reference()
    self.assertAlmostEqual(ref["reaction_right_kN"], 355 / 6, places=3)
    self.assertAlmostEqual(ref["reaction_left_kN"] + ref["reaction_right_kN"], 110.0, places=6)


if __name__ == "__main__":
  unittest.main()
