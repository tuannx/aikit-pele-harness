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

  def test_timeout_kills_entire_process_group(self):
    import os
    import time
    with tempfile.TemporaryDirectory() as td:
      pid_file = Path(td) / "child.pid"
      cmd = f"{sys.executable} -c \"import os, time; open('{pid_file}', 'w').write(str(os.getpid())); time.sleep(30)\""
      status = py_pit._run_test_cmd(Path(td), cmd, timeout_sec=0.6)
      self.assertEqual(status, "TIMEOUT")
      if pid_file.is_file():
        child_pid = int(pid_file.read_text().strip())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
          os.kill(child_pid, 0)

  def test_vitals_monitor_etime_and_runaway_classification(self):
    import vitals_monitor  # noqa: E402
    self.assertEqual(vitals_monitor.parse_etime_seconds("01:30"), 90)
    self.assertEqual(vitals_monitor.parse_etime_seconds("01:02:03"), 3723)
    self.assertEqual(vitals_monitor.parse_etime_seconds("2-00:00:10"), 172810)
    # Loop controller itself must NEVER be classified as runaway
    self.assertIsNone(vitals_monitor.classify_runaway({
        "pid": 100, "ppid": 1, "pgid": 100, "cpu_pct": 95.0, "etime_s": 600,
        "cmd": "/repo/.venv/bin/python /repo/tools/pele_improve_loop.py",
    }))
    # Orphan py-pit worker (ppid=1) -> kill immediately
    why_orphan = vitals_monitor.classify_runaway({
        "pid": 200, "ppid": 1, "pgid": 200, "cpu_pct": 95.0, "etime_s": 5,
        "cmd": "python /tmp/py-pit-w-abc/repo/run_local.py",
    })
    self.assertIsNotNone(why_orphan)
    self.assertIn("orphan", why_orphan)
    # High-CPU long-running unittest worker -> kill
    why_cpu = vitals_monitor.classify_runaway({
        "pid": 201, "ppid": 100, "pgid": 201, "cpu_pct": 94.5, "etime_s": 50,
        "cmd": "/aikit-pele-harness/.venv/bin/python -m unittest tests/test_auto_improve_and_gates.py",
    })
    self.assertIsNotNone(why_cpu)
    # Normal short unittest worker -> safe
    self.assertIsNone(vitals_monitor.classify_runaway({
        "pid": 202, "ppid": 100, "pgid": 202, "cpu_pct": 68.0, "etime_s": 5,
        "cmd": "/aikit-pele-harness/.venv/bin/python -m unittest tests/test_auto_improve_and_gates.py",
    }))


if __name__ == "__main__":
  unittest.main()
