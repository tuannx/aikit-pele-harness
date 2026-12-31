# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline tests for the Docker-free session and the beam-mini grader (no API key needed)."""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)

import local_session  # noqa: E402
import verify  # noqa: E402


def _load_beam_mini_grader():
  path = os.path.join(ROOT, "tasks", "beam-mini", "grader.py")
  spec = importlib.util.spec_from_file_location("beam_mini_grader", path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


grader = _load_beam_mini_grader()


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

  def test_exec_ok_flag_and_timeout_exit_code_contract(self):
    """Kills the ok=True -> False and timed-out exit_code -1 -> 0 mutants."""
    from unittest import mock

    class _FakeProc:
      returncode = 7

      def __init__(self):
        self.communicate_calls = 0
        self.killed = False

      async def communicate(self):
        self.communicate_calls += 1
        if self.communicate_calls == 1:
          raise asyncio.TimeoutError()
        return b"partial\n", None

      def kill(self):
        self.killed = True

    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d, quiet=True)
      good = asyncio.run(s.exec("exit 0"))
      self.assertIs(good["ok"], True)
      self.assertIs(good["timed_out"], False)
      self.assertEqual(good["exit_code"], 0)
      fake = _FakeProc()

      async def _fake_exec(*args, **kwargs):
        return fake

      with mock.patch.object(local_session.asyncio, "create_subprocess_exec",
                              _fake_exec):
        slow = asyncio.run(s.exec("sleep 5", timeout_sec=0.2))
      self.assertIs(slow["ok"], True)
      self.assertIs(slow["timed_out"], True)
      self.assertEqual(slow["exit_code"], -1)
      self.assertEqual(slow["output"], "partial\n")
      self.assertIs(fake.killed, True)

  def test_write_file_overwrites_by_default_and_reuses_existing_dirs(self):
    """Kills the append=False -> True default and makedirs(exist_ok=True) mutants."""
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d, quiet=True)
      self.assertEqual(
          asyncio.run(s.write_file("output/nested/a.txt", "first")), 5)
      self.assertEqual(asyncio.run(s.read_file("output/nested/a.txt")), b"first")
      # The parent directory already exists here: exist_ok=True must hold.
      self.assertEqual(asyncio.run(s.write_file("output/nested/a.txt", "no!")), 3)
      self.assertEqual(asyncio.run(s.read_file("output/nested/a.txt")), b"no!")
      # An explicit append=True still appends.
      self.assertEqual(
          asyncio.run(s.write_file("output/nested/a.txt", "!!", append=True)), 5)
      self.assertEqual(asyncio.run(s.read_file("output/nested/a.txt")), b"no!!!")

  def test_log_prints_with_flush_enabled(self):
    """Kills the flush=True -> False mutant on the harness log line."""
    from unittest import mock
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d)
      with mock.patch("builtins.print") as p:
        asyncio.run(s.log("hi"))
      p.assert_called_once_with("[harness] hi", flush=True)
      self.assertEqual(s.events, [("log", "hi")])

  def test_usage_defaults_add_no_tokens(self):
    """Kills the input/output/cache_read default 0 -> 1 mutants."""
    with tempfile.TemporaryDirectory() as d:
      s = local_session.LocalSession("x", d, quiet=True)
      asyncio.run(s.usage("m"))
      self.assertEqual(s.tokens,
                       {"input": 0, "output": 0, "cached": 0, "calls": 1})
      asyncio.run(s.usage("m", 10, 20, 30))
      self.assertEqual(s.tokens,
                       {"input": 10, "output": 20, "cached": 30, "calls": 2})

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
