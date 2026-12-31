# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Unit tests for tools/run_paired_bench.py provider selection, pacing, and resume."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import run_paired_bench as rpb  # noqa: E402


class RunPairedBenchTests(unittest.TestCase):

  def test_infer_provider_and_default_interval(self):
    self.assertEqual(rpb._infer_provider("auto", "gemini-3.5-flash-lite"), "gemini")
    self.assertEqual(rpb._infer_provider("auto", "gemini-helium"), "gemini")
    self.assertEqual(rpb._infer_provider("auto", "deepseek-flash"), "deepseek")
    self.assertEqual(rpb._infer_provider("openai", "gemini-helium"), "openai")
    self.assertEqual(rpb._default_min_interval("gemini"), "4.5")
    self.assertEqual(rpb._default_min_interval("deepseek"), "0.2")

  def test_run_one_passes_gemini_provider_and_timeout(self):
    captured = {}

    def fake_run(cmd, cwd, env, capture_output, text, timeout):
      captured["cmd"] = cmd
      captured["env"] = env
      captured["timeout"] = timeout
      out_idx = cmd.index("--out") + 1
      Path(cmd[out_idx]).write_text(json.dumps({
          "grade": {"score": 1.0, "checks": {"c1": True}},
          "tokens": {"calls": 4, "input": 1000, "cached": 500, "output": 200},
          "error": None,
      }), encoding="utf-8")
      return subprocess.CompletedProcess(cmd, 0, "", "")

    with mock.patch.object(rpb.subprocess, "run", side_effect=fake_run):
      row = rpb._run_one("v1", "beam-mini", "gemini-3.5-flash-lite", 15, "catalog", provider="auto", timeout_sec=720)
    self.assertEqual(row["score"], 1.0)
    self.assertEqual(row["calls"], 4)
    self.assertIsNone(row["error"])
    self.assertEqual(captured["timeout"], 720)
    self.assertEqual(captured["env"].get("DIRECT_MCP_CHARS"), "0")
    self.assertIn("--provider", captured["cmd"])
    self.assertEqual(captured["cmd"][captured["cmd"].index("--provider") + 1], "gemini")
    self.assertEqual(captured["cmd"][captured["cmd"].index("--min-interval") + 1], "4.5")

  def test_run_one_handles_timeout_cleanly(self):
    with mock.patch.object(rpb.subprocess, "run", side_effect=subprocess.TimeoutExpired(["x"], 10)):
      row = rpb._run_one("b0", "beam-mini", "gemini-3.5-flash-lite", 15, "catalog", timeout_sec=10)
    self.assertEqual(row["rc"], 124)
    self.assertIn("timeout", row["error"])

  def test_main_resume_skips_completed_and_writes_incremental_report(self):
    with tempfile.TemporaryDirectory() as td:
      out = Path(td) / "report.json"
      prev = {
          "rows": [{
              "arm": "b0", "task": "beam-mini", "score": 1.0, "failed": [],
              "calls": 5, "input_tokens": 100, "cached_tokens": 50,
              "cache_pct": 50.0, "output_tokens": 20, "cost_usd": 0.001,
              "rc": 0, "error": None,
          }],
      }
      out.write_text(json.dumps(prev), encoding="utf-8")
      seen = []

      def fake_one(arm, task, model, max_calls, mcp_mode, provider, min_interval, timeout_sec):
        seen.append((arm, task, provider))
        return {
            "arm": arm, "task": task, "score": 0.9, "failed": ["x"],
            "calls": 6, "input_tokens": 100, "cached_tokens": 60,
            "cache_pct": 60.0, "output_tokens": 30, "cost_usd": 0.002,
            "rc": 0, "error": None,
        }

      with mock.patch.object(rpb, "_run_one", side_effect=fake_one):
        rc = rpb.main([
            "--tasks", "beam-mini",
            "--arms", "b0,v1",
            "--model", "gemini-3.5-flash-lite",
            "--jobs", "1",
            "--resume",
            "--out", str(out),
        ])
      self.assertEqual(rc, 0)
      self.assertEqual(seen, [("v1", "beam-mini", "gemini")])
      rep = json.loads(out.read_text(encoding="utf-8"))
      self.assertEqual(rep["provider"], "gemini")
      self.assertEqual(rep["model"], "gemini-3.5-flash-lite")
      self.assertEqual(rep["arms"]["b0"]["mean_score"], 1.0)
      self.assertEqual(rep["arms"]["v1"]["mean_score"], 0.9)


if __name__ == "__main__":
  unittest.main()
