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


def _infer_provider(provider: str, model: str) -> str:
  if provider and provider != "auto":
    return provider
  low = (model or "").lower()
  if "gemini" in low:
    return "gemini"
  if "deepseek" in low:
    return "deepseek"
  return "auto"


def _default_min_interval(provider: str) -> str:
  return "4.5" if provider == "gemini" else "0.2"


def _run_one(
    arm: str,
    task: str,
    model: str,
    max_calls: int,
    mcp_mode: str,
    provider: str = "auto",
    min_interval: str | None = None,
    timeout_sec: int = 600,
) -> dict:
  py = _python_bin()
  eff_provider = _infer_provider(provider, model)
  eff_interval = min_interval if min_interval is not None else _default_min_interval(eff_provider)
  with tempfile.NamedTemporaryFile(prefix=f"paired-{arm}-{task}-", suffix=".json", delete=False) as tf:
    out_path = tf.name
  cmd = [
      py, str(ROOT / "run_local.py"),
      "--provider", eff_provider,
      "--model", model,
      "--task", str(ROOT / "tasks" / task),
      "--max-calls", str(max_calls),
      "--min-interval", str(eff_interval),
      "--out", out_path,
  ]
  env = os.environ.copy()
  if arm == "b0":
    cmd.append("--no-verify")
  else:
    cmd += ["--mcp-server", f"pele-calc={py} {ROOT / 'tools' / 'pele_calc_mcp.py'}"]
    if mcp_mode == "catalog":
      env["DIRECT_MCP_CHARS"] = "0"
  err = None
  rc = 1
  data = {}
  try:
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout_sec)
    rc = proc.returncode
    if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
      data = json.loads(Path(out_path).read_text(encoding="utf-8"))
    err = data.get("error") or (proc.stderr.strip()[-240:] if rc != 0 and not data else None)
  except subprocess.TimeoutExpired:
    rc = 124
    err = f"subprocess timeout after {timeout_sec}s"
  except OSError as exc:
    # Launch failure (missing interpreter, bad cwd, EAGAIN): record an error row
    # instead of aborting the whole paired bench. rc keeps its non-zero default.
    err = f"subprocess launch failed: {exc}"[:240]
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
      "rc": rc,
      "error": err,
  }


def summarize_paired(
    rows: list[dict],
    tasks: tuple[str, ...],
    model: str | None = None,
    provider: str | None = None,
) -> dict:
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
        "errors": sum(1 for v in vals if v.get("error") or v.get("rc", 0) != 0),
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
  summary = {
      "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
      "tasks": list(tasks),
      "arms": arm_totals,
      "delta_v1_minus_b0": delta,
      "rows": rows,
  }
  if model is not None:
    summary["model"] = model
  if provider is not None:
    summary["provider"] = provider
  return summary


def _write_report(out_path: Path, rows: list[dict], tasks: tuple[str, ...], model: str, provider: str) -> dict:
  ordered = sorted(rows, key=lambda r: (r["arm"], tasks.index(r["task"]) if r["task"] in tasks else 999))
  report = summarize_paired(ordered, tasks, model=model, provider=provider)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  tmp = out_path.with_suffix(out_path.suffix + ".tmp")
  tmp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
  tmp.replace(out_path)
  return report


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--suite", choices=tuple(SUITES.keys()), default="hard")
  ap.add_argument("--tasks", default="", help="comma-separated override task names")
  ap.add_argument("--arms", default="b0,v1", help="comma-separated arms (b0, v1)")
  ap.add_argument("--provider", choices=("auto", "deepseek", "gemini", "openai"), default="auto")
  ap.add_argument("--model", default="deepseek-flash")
  ap.add_argument("--min-interval", default=None, help="seconds between calls (default 4.5 gemini, 0.2 deepseek)")
  ap.add_argument("--max-calls", type=int, default=15)
  ap.add_argument("--timeout-sec", type=int, default=600, help="per-run subprocess timeout in seconds")
  ap.add_argument("--mcp-mode", default="catalog", choices=("direct", "catalog"))
  ap.add_argument("--jobs", type=int, default=2, help="parallel arm/task workers")
  ap.add_argument("--resume", action="store_true", help="skip completed rc==0 pairs already in --out")
  ap.add_argument("--out", default=str(ROOT / "runs" / "paired_bench_report.json"))
  args = ap.parse_args(argv)

  eff_provider = _infer_provider(args.provider, args.model)
  tasks = tuple(t.strip() for t in args.tasks.split(",") if t.strip()) if args.tasks else SUITES[args.suite]
  arms = [a.strip() for a in args.arms.split(",") if a.strip() in ("b0", "v1")]
  pairs = [(arm, task) for arm in arms for task in tasks]

  out_path = Path(args.out)
  rows: list[dict] = []
  done_pairs: set[tuple[str, str]] = set()
  if args.resume and out_path.is_file():
    try:
      prev = json.loads(out_path.read_text(encoding="utf-8"))
      for r in prev.get("rows") or []:
        key = (r.get("arm"), r.get("task"))
        if key in pairs and r.get("rc") == 0 and not r.get("error"):
          rows.append(r)
          done_pairs.add(key)
    except (OSError, ValueError):
      pass

  todo = [p for p in pairs if p not in done_pairs]
  with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
    futs = {
        ex.submit(
            _run_one, arm, task, args.model, args.max_calls, args.mcp_mode,
            eff_provider, args.min_interval, args.timeout_sec,
        ): (arm, task)
        for arm, task in todo
    }
    for fut in concurrent.futures.as_completed(futs):
      r = fut.result()
      rows.append(r)
      _write_report(out_path, rows, tasks, args.model, eff_provider)
      err_suffix = f" err={r['error'][:80]!r}" if r.get("error") else ""
      print(
          f"[paired] [{r['arm']}] {r['task']:26s} score={r['score']:.3f} calls={r['calls']:2d} "
          f"cache={r['cache_pct']:5.1f}% cost=${r['cost_usd']:.5f} failed={r['failed']}{err_suffix}",
          flush=True,
      )

  report = _write_report(out_path, rows, tasks, args.model, eff_provider)
  print("\n=== SUMMARY ===", flush=True)
  print(json.dumps({
      "provider": eff_provider,
      "model": args.model,
      "arms": report["arms"],
      "delta_v1_minus_b0": report["delta_v1_minus_b0"],
  }, indent=2), flush=True)
  return 0


if __name__ == "__main__":
  sys.exit(main())
