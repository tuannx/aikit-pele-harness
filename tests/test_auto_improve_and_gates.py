# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline unit tests for pre_push_gate, hooks_guard, and auto_improve workflow."""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import auto_improve  # noqa: E402
import pre_push_gate  # noqa: E402


class WorkflowAndGateTests(unittest.TestCase):

  def test_pre_push_gate_self_test_and_tiers(self):
    self.assertEqual(pre_push_gate.run_self_test(), 0)
    self.assertEqual(pre_push_gate.classify_tier(["serve.py", "docs/x.md"])[0], 3)
    self.assertEqual(pre_push_gate.classify_tier(["alien/pele_eng_kernel.aln"])[0], 2)
    self.assertEqual(pre_push_gate.classify_tier([".alien-harness/skills/x/SKILL.md"])[0], 1)

  def test_hooks_guard_blocks_taskbridge_and_secrets_and_allows_normal(self):
    script = os.path.join(ROOT, "tools", "hooks_guard.py")
    # Block taskbridge.py edit
    p1 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "edit_file", "tool_input": {"path": "taskbridge.py"}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p1.returncode, 2)
    # Block secret literal
    fake_tok = "ghp_" + "A" * 24
    p2 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "write_file", "tool_input": {"path": "a.py", "content": fake_tok}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p2.returncode, 2)
    # Allow clean edit
    p3 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "edit_file", "tool_input": {"path": "verify.py", "new_text": "ok"}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p3.returncode, 0)

  def test_verifier_taint_and_kill_switch(self):
    taints = auto_improve.check_verifier_taint(
        ["taskbridge.py", ".arcade-attest/decision-record.json"],
        "+@unittest.skip('flaky')\n+PIT_MIN_SCORE ?= 7000\n",
    )
    self.assertGreaterEqual(len(taints), 4)
    self.assertEqual(auto_improve.check_verifier_taint(["verify.py"], "+x = 1\n"), [])

    prev = os.environ.get("PELE_IMPROVE_KILL")
    try:
      os.environ["PELE_IMPROVE_KILL"] = "1"
      active, why = auto_improve.kill_switch_active()
      self.assertTrue(active)
      self.assertIn("PELE_IMPROVE_KILL", why)
    finally:
      if prev is None:
        os.environ.pop("PELE_IMPROVE_KILL", None)
      else:
        os.environ["PELE_IMPROVE_KILL"] = prev

  def test_synthetic_public_benchmark_scores_perfect_offline(self):
    res = auto_improve.run_synthetic_public_benchmark()
    self.assertTrue(res["all_perfect"], res)
    self.assertEqual(res["mean_score"], 1.0)
    self.assertEqual(set(res["tasks"].keys()), {"beam-mini", "footing-mini", "diaphragm-mini"})


if __name__ == "__main__":
  unittest.main()
