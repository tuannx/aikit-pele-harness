# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Unit tests for tools/py_pit.py AST mutation engine and K-run stability classifier."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import py_pit  # noqa: E402


class PyPitTests(unittest.TestCase):

  def test_k_run_classifier(self):
    self.assertEqual(py_pit.classify_k_runs(["KILLED", "KILLED"]), "KILLED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["TIMEOUT", "TIMEOUT"]), "KILLED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["SURVIVED", "SURVIVED"]), "SURVIVED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["KILLED", "SURVIVED"]), "FLAKY_SUSPECT")
    self.assertEqual(py_pit.classify_k_runs([]), "UNKNOWN")

  def test_mutation_run_achieves_high_score_on_mini_module(self):
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d)
      (repo / "calc.py").write_text(
          '"""doc."""\ndef clamp_pos(x, hi):\n  if x < 0:\n    return 0\n  if x > hi:\n    return hi\n  return x + 1\n',
          encoding="utf-8",
      )
      (repo / "test_calc.py").write_text(
          "import unittest, calc\n"
          "class T(unittest.TestCase):\n"
          "  def test_all(self):\n"
          "    self.assertEqual(calc.clamp_pos(-1, 5), 0)\n"
          "    self.assertEqual(calc.clamp_pos(0, 5), 1)\n"
          "    self.assertEqual(calc.clamp_pos(5, 5), 6)\n"
          "    self.assertEqual(calc.clamp_pos(6, 5), 5)\n"
          "if __name__ == '__main__': unittest.main()\n",
          encoding="utf-8",
      )
      report = py_pit.run_mutation_suite(
          repo_root=repo,
          target_rel="calc.py",
          test_cmd=f"{sys.executable} -m unittest test_calc.py",
          jobs=2,
          k_runs=2,
      )
      self.assertEqual(report["verdict"], "pass")
      self.assertEqual(report["baseline_status"], "PASS")
      self.assertGreater(report["total"], 4)
      self.assertEqual(report["score_bps"], 10000, report)
      md = py_pit.format_markdown(report)
      self.assertIn("10000 bps", md)


if __name__ == "__main__":
  unittest.main()
