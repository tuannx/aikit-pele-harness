#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Scripted Paired A/B PELE Benchmark Runner (b0 baseline vs v1 harness + pele-calc MCP).

Automates reproducible paired measurements across public PELE tasks with exact
score/call/cache/cost deltas and a deterministic `cost(v1) <= cost(b0)` report.
"""
import argparse
import concurrent.futures
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import colab_batch  # noqa: E402

SUITES = {
    "quick": ("beam-mini", "footing-mini", "diaphragm-mini"),
    "hard": (
        "steel-frame-opt",
        "datahall-mep-sizing",
        "geotech-mat-seismic",
        "rc-beam-aci318",
        "hvac-psychrometrics-ahu",
        "retaining-wall-seismic-mo",
    ),
    "hard2": (
        "wind-load-asce7",
        "fire-sprinkler-nfpa13",
        "stormwater-rational-detention",
        "electrical-feeder-voltage-drop",
        "pile-group-geotech",
    ),
    "all": (
        "beam-mini",
        "footing-mini",
        "diaphragm-mini",
        "mep-cooling-mini",
        "shoring-mini",
        "steel-frame-opt",
        "datahall-mep-sizing",
        "geotech-mat-seismic",
        "rc-beam-aci318",
        "hvac-psychrometrics-ahu",
        "retaining-wall-seismic-mo",
        "wind-load-asce7",
        "fire-sprinkler-nfpa13",
        "stormwater-rational-detention",
        "electrical-feeder-voltage-drop",
        "pile-group-geotech",
    ),
}


def _python_bin() -> str:
  venv_py = ROOT / ".venv" / "bin" / "python"
  return str(venv_py) if venv_py.is_file() else sys.executable


def _run_one(arm: str, task: str, model: str, max_calls: int, mcp_mode: str) -> dict:
  py = _python_bin()
  with tempfile.NamedTemporaryFile(prefix=f"paired-{arm}-{task}-", suffix=".json", delete=False) as tf:
    out_path = tf.name
  cmd = [
      py, str(ROOT / "run_local.py"),
      "--provider", "deepseek",
      "--model", model,
      "--task", str(ROOT / "tasks" / task),
      "--max-calls", str(max_calls),
      "--min-interval", "0.2",
      "--out", out_path,
  ]
  env = os.environ.copy()
  if arm == "b0":
    cmd.append("--no-verify")
  else:
    cmd += ["--mcp-server", f"pele-calc={py} {ROOT / 'tools' / 'pele_calc_mcp.py'}"]
    if mcp_mode == "catalog":
      env["DIRECT_MCP_CHARS"] = "0"
  try:
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    data = json.loads(Path(out_path).read_text(encoding="utf-8")) if os.path.isfile(out_path) and os.path.getsize(out_path) > 0 else {}
  finally:
    if os.path.exists(out_path):
      os.unlink(out_path)
  grade = data.get("grade") or {}
  tokens = data.get("tokens") or {}
  inp = int(tokens.get("input") or 0)
  cac = int(tokens.get("cached") or 0)
  cost = float(colab_batch.cost_proxy(tokens, model=model) or 0.0)
  return {
      "arm": arm,
      "task": task,
      "score": float(grade.get("score") or 0.0),
      "failed": [k for k, v in (grade.get("checks") or {}).items() if not v],
      "calls": int(tokens.get("calls") or 0),
      "input_tokens": inp,
      "cached_tokens": cac,
      "cache_pct": round((100.0 * cac / inp), 1) if inp else 0.0,
      "output_tokens": int(tokens.get("output") or 0),
      "cost_usd": round(cost, 6),
      "rc": proc.returncode,
  }


def summarize_paired(rows: list[dict], tasks: tuple[str, ...]) -> dict:
  by_arm: dict[str, dict[str, dict]] = {}
  for r in rows:
    by_arm.setdefault(r["arm"], {})[r["task"]] = r
  arm_totals = {}
  for arm, tmap in by_arm.items():
    vals = [tmap[t] for t in tasks if t in tmap]
    arm_totals[arm] = {
        "tasks": len(vals),
        "mean_score": round(sum(v["score"] for v in vals) / max(1, len(vals)), 4),
        "total_calls": sum(v["calls"] for v in vals),
        "total_cost_usd": round(sum(v["cost_usd"] for v in vals), 6),
    }
  delta = None
  if "b0" in arm_totals and "v1" in arm_totals:
    b0, v1 = arm_totals["b0"], arm_totals["v1"]
    delta = {
        "score_delta": round(v1["mean_score"] - b0["mean_score"], 4),
        "calls_delta": v1["total_calls"] - b0["total_calls"],
        "cost_delta_usd": round(v1["total_cost_usd"] - b0["total_cost_usd"], 6),
        "cost_le_baseline": v1["total_cost_usd"] <= b0["total_cost_usd"],
        "calls_le_baseline": v1["total_calls"] <= b0["total_calls"],
    }
  return {
      "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
      "tasks": list(tasks),
      "arms": arm_totals,
      "delta_v1_minus_b0": delta,
      "rows": rows,
  }


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--suite", choices=tuple(SUITES.keys()), default="hard")
  ap.add_argument("--tasks", default="", help="comma-separated override task names")
  ap.add_argument("--arms", default="b0,v1", help="comma-separated arms (b0, v1)")
  ap.add_argument("--model", default="deepseek-flash")
  ap.add_argument("--max-calls", type=int, default=15)
  ap.add_argument("--mcp-mode", default="catalog", choices=("direct", "catalog"))
  ap.add_argument("--jobs", type=int, default=2, help="parallel arm/task workers")
  ap.add_argument("--out", default=str(ROOT / "runs" / "paired_bench_report.json"))
  args = ap.parse_args(argv)

  tasks = tuple(t.strip() for t in args.tasks.split(",") if t.strip()) if args.tasks else SUITES[args.suite]
  arms = [a.strip() for a in args.arms.split(",") if a.strip() in ("b0", "v1")]
  pairs = [(arm, task) for arm in arms for task in tasks]

  rows = []
  with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
    futs = {ex.submit(_run_one, arm, task, args.model, args.max_calls, args.mcp_mode): (arm, task) for arm, task in pairs}
    for fut in concurrent.futures.as_completed(futs):
      r = fut.result()
      rows.append(r)
      print(
          f"[paired] [{r['arm']}] {r['task']:26s} score={r['score']:.3f} calls={r['calls']:2d} "
          f"cache={r['cache_pct']:5.1f}% cost=${r['cost_usd']:.5f} failed={r['failed']}",
          flush=True,
      )

  rows.sort(key=lambda r: (r["arm"], tasks.index(r["task"]) if r["task"] in tasks else 999))
  report = summarize_paired(rows, tasks)
  out_path = Path(args.out)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
  print("\n=== SUMMARY ===", flush=True)
  print(json.dumps({"arms": report["arms"], "delta_v1_minus_b0": report["delta_v1_minus_b0"]}, indent=2), flush=True)
  return 0


if __name__ == "__main__":
  sys.exit(main())
