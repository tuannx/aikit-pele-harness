#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Parallel Vitals Monitor & Runaway-Process Watchdog for aikit-pele-harness.

Runs alongside com.aikitllc.pele-auto-improve (every 60s via launchd) to:
1. Capture system & PELE-loop vitals (loadavg, PELE CPU%, RSS MB, active worktrees, temp dirs).
2. Detect and kill orphan/runaway py_pit/unittest/run_local/alien-harness process groups before
   they can spin at ~95% CPU.
3. Prune stale /tmp/py-pit-w-* directories older than 30 minutes.
4. Append structured JSONL telemetry to runs/improve/vitals.jsonl.
"""
import argparse
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VITALS_LOG = ROOT / "runs" / "improve" / "vitals.jsonl"


def parse_etime_seconds(etime: str) -> int:
  """Parses POSIX ps etime ('[[dd-]hh:]mm:ss') into total elapsed seconds."""
  s = (etime or "").strip()
  if not s:
    return 0
  days = 0
  if "-" in s:
    d_part, s = s.split("-", 1)
    try:
      days = int(d_part)
    except ValueError:
      days = 0
  parts = [p for p in s.split(":") if p]
  try:
    nums = [int(p) for p in parts]
  except ValueError:
    return 0
  if len(nums) == 3:
    return days * 86400 + nums[0] * 3600 + nums[1] * 60 + nums[2]
  if len(nums) == 2:
    return days * 86400 + nums[0] * 60 + nums[1]
  if len(nums) == 1:
    return days * 86400 + nums[0]
  return 0


def parse_ps_lines(lines: list[str]) -> list[dict]:
  """Parses `ps -axo pid,ppid,pgid,%cpu,rss,etime,command` rows for PELE-related processes."""
  out = []
  for raw in lines:
    ln = raw.strip()
    if not ln:
      continue
    if ln.startswith("PID"):
      continue
    parts = ln.split(None, 6)
    if len(parts) < 7:
      continue
    try:
      pid = int(parts[0])
      ppid = int(parts[1])
      pgid = int(parts[2])
      cpu = float(parts[3])
      rss_kb = int(parts[4])
    except ValueError:
      continue
    etime_s = parse_etime_seconds(parts[5])
    cmd = parts[6]
    if pid == os.getpid() or "vitals_monitor.py" in cmd:
      continue
    if not any(k in cmd for k in ("aikit-pele-harness", "py-pit-w-", "pele_improve_loop", "pele_calc_mcp", "alien-harness")):
      continue
    out.append({
        "pid": pid,
        "ppid": ppid,
        "pgid": pgid,
        "cpu_pct": cpu,
        "rss_mb": round(rss_kb / 1024.0, 2),
        "etime_s": etime_s,
        "cmd": cmd,
    })
  return out


def classify_runaway(
    proc: dict,
    *,
    max_pit_worker_s: int = 90,
    max_cpu_pct: float = 85.0,
    max_high_cpu_s: int = 45,
    max_harness_s: int = 960,
    max_suite_s: int = 360,
) -> str | None:
  """Returns a kill reason string if `proc` is an orphan/runaway PELE worker, else None.

  The last two limits must stay above AGENT_TIMEOUT_S and GATE_TIMEOUT_S of pele_improve_loop.py.
  """
  cmd = proc.get("cmd", "")
  ppid = int(proc.get("ppid", 0))
  etime_s = int(proc.get("etime_s", 0))
  cpu = float(proc.get("cpu_pct", 0.0))

  is_loop_ctrl = "run-pele-improve-loop.sh" in cmd or "pele_improve_loop.py" in cmd
  if is_loop_ctrl:
    return None

  is_pit_child = ("py-pit-w-" in cmd) or ("-m unittest" in cmd and "aikit-pele-harness" in cmd)
  if is_pit_child:
    if ppid == 1:
      return f"orphan py_pit/unittest worker (ppid=1, cpu={cpu:.1f}%, etime={etime_s}s)"
    if "-m unittest discover" in cmd:  # the complete suite of the gate
      return f"stuck test suite (etime={etime_s}s >= {max_suite_s}s, cpu={cpu:.1f}%)" if etime_s >= max_suite_s else None
    if etime_s >= max_pit_worker_s:
      return f"runaway py_pit/unittest worker (etime={etime_s}s >= {max_pit_worker_s}s, cpu={cpu:.1f}%)"
    if cpu >= max_cpu_pct and etime_s >= max_high_cpu_s:
      return f"high-CPU py_pit/unittest worker (cpu={cpu:.1f}% >= {max_cpu_pct}%, etime={etime_s}s)"

  if "alien-harness" in cmd and "aikit-pele-harness" in cmd:
    if etime_s >= max_harness_s:
      return f"stuck alien-harness process (etime={etime_s}s >= {max_harness_s}s, cpu={cpu:.1f}%)"

  return None


def terminate_process(pid: int, pgid: int, dry_run: bool = False) -> bool:
  """Terminates a runaway worker cleanly (SIGTERM then SIGKILL)."""
  if dry_run:
    return True
  target_pg = pgid if pgid > 1 and pgid != os.getpgrp() else None
  for sig in (signal.SIGTERM, signal.SIGKILL):
    try:
      if target_pg is not None:
        os.killpg(target_pg, sig)
      else:
        os.kill(pid, sig)
    except ProcessLookupError:
      return True
    except PermissionError:
      try:
        os.kill(pid, sig)
      except (ProcessLookupError, PermissionError):
        return False
    if sig == signal.SIGTERM:
      time.sleep(0.5)
  return True


def prune_stale_pit_dirs(max_age_s: int = 1800, dry_run: bool = False) -> int:
  """Removes stale /tmp/py-pit-w-* directories older than max_age_s.

  Symlinked entries are neither followed nor counted (a world-writable /tmp lets
  any user plant `py-pit-w-*` symlinks; shutil.rmtree refuses them anyway), and
  a directory only counts as pruned once it is actually gone.
  """
  tmp_dir = Path(tempfile.gettempdir())
  now = time.time()
  removed = 0
  for p in tmp_dir.glob("py-pit-w-*"):
    try:
      if p.is_symlink():
        continue
      if not p.is_dir():
        continue
      if (now - p.stat().st_mtime) < max_age_s:
        continue
      if dry_run:
        removed += 1
        continue
      shutil.rmtree(p, ignore_errors=True)
      if not p.exists():
        removed += 1
    except OSError:
      continue
  return removed


def _run_capture(argv: list[str], timeout: int) -> str:
  """Runs argv and returns its stdout, degrading to "" on any OS/timeout failure.

  The watchdog runs unattended every 60s: a missing, slow or killed `ps`/`git`
  must yield an empty snapshot, never an exception that aborts the loop.
  """
  try:
    res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
  except (OSError, subprocess.SubprocessError):
    return ""
  return res.stdout or ""


def collect_vitals(
    *,
    dry_run: bool = False,
    max_pit_worker_s: int = 90,
    max_cpu_pct: float = 85.0,
    max_high_cpu_s: int = 45,
) -> dict:
  ps_out = _run_capture(["ps", "-axo", "pid,ppid,pgid,%cpu,rss,etime,command"], 15)
  procs = parse_ps_lines(ps_out.splitlines())
  killed = []
  for pr in procs:
    why = classify_runaway(
        pr,
        max_pit_worker_s=max_pit_worker_s,
        max_cpu_pct=max_cpu_pct,
        max_high_cpu_s=max_high_cpu_s,
    )
    if why:
      ok = terminate_process(pr["pid"], pr["pgid"], dry_run=dry_run)
      killed.append({"pid": pr["pid"], "pgid": pr["pgid"], "reason": why, "killed": ok, "cmd": pr["cmd"][:160]})

  pruned = prune_stale_pit_dirs(dry_run=dry_run)
  wt_out = _run_capture(["git", "-C", str(ROOT), "worktree", "list", "--porcelain"], 10)
  wt_count = sum(1 for ln in wt_out.splitlines() if ln.startswith("worktree "))
  try:
    la1, la5, la15 = os.getloadavg()
  except OSError:
    la1, la5, la15 = 0.0, 0.0, 0.0

  return {
      "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
      "load_avg": [round(la1, 2), round(la5, 2), round(la15, 2)],
      "cpu_count": os.cpu_count() or 1,
      "pele_proc_count": len(procs),
      "pele_cpu_pct_total": round(sum(p["cpu_pct"] for p in procs), 1),
      "pele_rss_mb_total": round(sum(p["rss_mb"] for p in procs), 1),
      "worktree_count": wt_count,
      "stale_pit_dirs_pruned": pruned,
      "killed_runaways": killed,
      "dry_run": dry_run,
  }


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--dry-run", action="store_true", help="report vitals & detections without killing")
  ap.add_argument("--out", default=str(DEFAULT_VITALS_LOG), help="JSONL vitals log path")
  ap.add_argument("--max-pit-worker-s", type=int, default=90)
  ap.add_argument("--max-cpu-pct", type=float, default=85.0)
  ap.add_argument("--max-high-cpu-s", type=int, default=45)
  args = ap.parse_args(argv)

  snap = collect_vitals(
      dry_run=args.dry_run,
      max_pit_worker_s=args.max_pit_worker_s,
      max_cpu_pct=args.max_cpu_pct,
      max_high_cpu_s=args.max_high_cpu_s,
  )
  out_path = Path(args.out)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  with open(out_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(snap) + "\n")

  status = "ALERT_KILLED" if snap["killed_runaways"] else "OK"
  print(
      f"[vitals] {status} load={snap['load_avg'][0]}/{snap['cpu_count']} "
      f"procs={snap['pele_proc_count']} cpu={snap['pele_cpu_pct_total']}% "
      f"rss={snap['pele_rss_mb_total']}MB wt={snap['worktree_count']} "
      f"killed={len(snap['killed_runaways'])} pruned_tmp={snap['stale_pit_dirs_pruned']}",
      flush=True,
  )
  for k in snap["killed_runaways"]:
    print(f"[vitals]   KILLED pid={k['pid']} pgid={k['pgid']}: {k['reason']}", flush=True)
  return 0


if __name__ == "__main__":
  sys.exit(main())
