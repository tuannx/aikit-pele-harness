# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Unit tests for tools/build_writeup_figures.py."""
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_writeup_figures as bwf  # noqa: E402


class BuildWriteupFiguresTests(unittest.TestCase):

  def test_generate_all_produces_four_valid_svgs(self):
    with tempfile.TemporaryDirectory() as td:
      out_dir = Path(td) / "figs"
      ple = Path(td) / "ple_results.json"
      ple.write_text(json.dumps({
          "tasks": [
              {"id": "data-hall-mep-routing", "score": 0.65, "cost_usd": 0.19},
              {"id": "foundation-strategy", "score": 0.80, "cost_usd": 0.24},
          ],
      }), encoding="utf-8")
      written = bwf.generate_all(out_dir=out_dir, ple_results_path=ple)
      names = sorted(p.name for p in written)
      self.assertEqual(
          names,
          [
              "fig0_cover.svg",
              "fig1_architecture.svg",
              "fig2_score_vs_cost.svg",
              "fig3_failure_breakdown.svg",
          ],
      )
      for p in written:
        root = ET.fromstring(p.read_text(encoding="utf-8"))
        self.assertTrue(root.tag.endswith("svg"), p.name)
        self.assertGreater(p.stat().st_size, 500)

  def test_main_cli_handles_missing_optional_inputs(self):
    with tempfile.TemporaryDirectory() as td:
      out_dir = Path(td) / "out"
      rc = bwf.main([
          "--out-dir", str(out_dir),
          "--summary", str(Path(td) / "missing_summary.json"),
          "--gemini-public", str(Path(td) / "missing_g.json"),
          "--deepseek-public", str(Path(td) / "missing_d.json"),
      ])
      self.assertEqual(rc, 0)
      self.assertTrue((out_dir / "fig1_architecture.svg").is_file())
      self.assertTrue((out_dir / "fig2_score_vs_cost.svg").is_file())


if __name__ == "__main__":
  unittest.main()
