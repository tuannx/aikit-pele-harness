#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Deterministic Python AST mutation testing engine (py_pit) with K-run stability verdicts.

Zero external dependencies (Python stdlib only). Inspired by AIKitLLC/alien-pit and
tuannx/pit-flaky-mcp: generates deterministic AST mutants over a Python target module,
executes the target test suite in isolated staged copies, classifies mutant stability
across K runs (KILLED_CONFIRMED / SURVIVED_CONFIRMED / FLAKY_SUSPECT / BASELINE_FLAKY),
gives no score to tests that read the target's source text (TESTS_READ_SOURCE_TEXT),
and enforces a basis-points (--min-score-bps) mutation gate with JSON/Markdown reports.
"""
import argparse
import ast
import concurrent.futures
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proc_tree  # noqa: E402

GUARD_DIR = Path(__file__).resolve().parent / "pit_guard"

BINOP_MUTATIONS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult,
    ast.Mod: ast.Mult,
}

CMP_MUTATIONS = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}

BOOLOP_MUTATIONS = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}


@dataclass(frozen=True)
class MutantSpec:
  mutant_id: int
  kind: str
  line: int
  col: int
  description: str
  mutated_source: str


def _is_docstring_expr(parent_body, stmt):
  return (
      bool(parent_body)
      and parent_body[0] is stmt
      and isinstance(stmt, ast.Expr)
      and isinstance(stmt.value, ast.Constant)
      and isinstance(stmt.value.value, str)
  )


def _docstring_node_ids(tree):
  ids = set()
  for node in ast.walk(tree):
    body = getattr(node, "body", None)
    if isinstance(body, list) and body and _is_docstring_expr(body, body[0]):
      ids.add(id(body[0].value))
  return ids


def _collect_mutant_sites(source: str, max_mutants: int = 0, lines_filter=None):
  tree = ast.parse(source)
  doc_ids = _docstring_node_ids(tree)
  sites = []

  def _walk(node, path):
    for field, value in ast.iter_fields(node):
      if isinstance(value, list):
        for idx, item in enumerate(value):
          if isinstance(item, ast.AST):
            _visit(item, path + [(field, idx)])
      elif isinstance(value, ast.AST):
        _visit(value, path + [(field, None)])

  def _visit(node, path):
    line = getattr(node, "lineno", None)  # every node that can be mutated has a position
    col = getattr(node, "col_offset", None)
    allow = lines_filter is None or line in lines_filter
    if allow:
      if isinstance(node, ast.BinOp) and type(node.op) in BINOP_MUTATIONS:
        op_t = type(node.op)
        rep_t = BINOP_MUTATIONS[op_t]
        sites.append((path, "binop", line, col, f"{op_t.__name__}->{rep_t.__name__}", rep_t))
      elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP_MUTATIONS:
        op_t = type(node.ops[0])
        rep_t = CMP_MUTATIONS[op_t]
        sites.append((path, "compare", line, col, f"{op_t.__name__}->{rep_t.__name__}", rep_t))
      elif isinstance(node, ast.BoolOp) and type(node.op) in BOOLOP_MUTATIONS:
        op_t = type(node.op)
        rep_t = BOOLOP_MUTATIONS[op_t]
        sites.append((path, "boolop", line, col, f"{op_t.__name__}->{rep_t.__name__}", rep_t))
      elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        sites.append((path, "negate_drop", line, col, "drop not", None))
      elif isinstance(node, ast.Constant) and id(node) not in doc_ids:
        if isinstance(node.value, bool):
          sites.append((path, "bool_const", line, col, f"{node.value}->{not node.value}", not node.value))
        elif isinstance(node.value, int) and node.value in (0, 1):
          rep = 1 if node.value == 0 else 0
          sites.append((path, "int_const", line, col, f"{node.value}->{rep}", rep))
    _walk(node, path)

  _walk(tree, [])
  if max_mutants > 0:
    sites = sites[:max_mutants]
  mutants = []
  for mid, (path, kind, line, col, desc, payload) in enumerate(sites, 1):
    mut_tree = copy.deepcopy(tree)
    parent = mut_tree
    for field, idx in path[:-1]:
      val = getattr(parent, field)
      parent = val[idx] if idx is not None else val
    last_field, last_idx = path[-1]
    target = getattr(parent, last_field)[last_idx] if last_idx is not None else getattr(parent, last_field)
    if kind == "binop":
      target.op = payload()
    elif kind == "compare":
      target.ops[0] = payload()
    elif kind == "boolop":
      target.op = payload()
    elif kind == "negate_drop":
      replacement = target.operand
      if last_idx is not None:
        getattr(parent, last_field)[last_idx] = replacement
      else:
        setattr(parent, last_field, replacement)
    elif kind in ("bool_const", "int_const"):
      target.value = payload
    ast.fix_missing_locations(mut_tree)
    mut_src = ast.unparse(mut_tree) + "\n"
    mutants.append(MutantSpec(mid, kind, line, col, desc, mut_src))
  return mutants


def site_key(result: dict) -> tuple:
  """Names a mutant by its place and kind, from an entry of a report."""
  return result["line"], result["col"], result["kind"], result["description"]


def _copy_repo_for_worker(repo_root: Path, dest: Path):
  ignore = shutil.ignore_patterns(
      ".git", ".venv", "__pycache__", "runs", "artifacts", "build", ".alien-worktrees",
      "*.pyc", "pele-run*",
  )
  shutil.copytree(repo_root, dest, ignore=ignore, dirs_exist_ok=True)


def _run_test_cmd(cwd: Path, test_cmd: str, timeout_sec: float, env: dict | None = None):
  proc = subprocess.Popen(
      test_cmd,
      cwd=str(cwd),
      env=env,
      shell=True,
      stdout=subprocess.DEVNULL,
      stderr=subprocess.DEVNULL,
      start_new_session=True,
  )
  try:
    rc = proc.wait(timeout=timeout_sec)
    return "KILLED" if rc != 0 else "SURVIVED"
  except subprocess.TimeoutExpired:
    proc_tree.kill_tree(proc.pid)
    try:
      proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
      pass
    return "TIMEOUT"
  finally:
    if proc.poll() is None:
      proc_tree.kill_tree(proc.pid)


def _check_baseline(base_dir: Path, target_rel: str, source: str, test_cmd: str, timeout_sec: float, k_runs: int):
  """Runs the tests on code without a fault. Returns (status, run results, test lines that read the source)."""
  runs = [_run_test_cmd(base_dir, test_cmd, timeout_sec) for _ in range(max(1, k_runs))]
  if any(r != "SURVIVED" for r in runs):
    return "BASELINE_FLAKY", runs, []
  # Tests that look at the source text see every mutant, whatever it does. Mutants are written by
  # ast.unparse, which changes quotes and drops comments, so do the same here and watch who reads it.
  target = base_dir / target_rel
  target.write_text(ast.unparse(ast.parse(source)) + "\n", encoding="utf-8")
  log = base_dir.parent / "readers.txt"
  env = {
      **os.environ,
      "PYTHONPATH": os.pathsep.join(filter(None, (str(GUARD_DIR), os.environ.get("PYTHONPATH")))),
      "PY_PIT_GUARD_TARGET": os.path.realpath(target),
      "PY_PIT_GUARD_REPO": os.path.realpath(base_dir),
      "PY_PIT_GUARD_LOG": str(log),
  }
  runs.append(_run_test_cmd(base_dir, test_cmd, timeout_sec, env))
  readers = sorted(set(log.read_text(encoding="utf-8").splitlines())) if log.exists() else []
  if readers:
    return "TESTS_READ_SOURCE_TEXT", runs, readers
  if runs[-1] == "KILLED":
    target.write_text(source, encoding="utf-8")
    runs.append(_run_test_cmd(base_dir, test_cmd, timeout_sec))
    return ("TESTS_READ_SOURCE_TEXT" if runs[-1] == "SURVIVED" else "BASELINE_FLAKY"), runs, []
  return ("PASS" if runs[-1] == "SURVIVED" else "BASELINE_FLAKY"), runs, []


def classify_k_runs(statuses: list[str]) -> str:
  """Deterministic pit-flaky-mcp style K-run mutant stability classifier."""
  if not statuses:
    return "UNKNOWN"
  uniq = set(statuses)
  if len(uniq) > 1:
    return "FLAKY_SUSPECT"
  only = statuses[0]
  if only in ("KILLED", "TIMEOUT"):
    return "KILLED_CONFIRMED"
  if only == "SURVIVED":
    return "SURVIVED_CONFIRMED"
  return "UNKNOWN"


def run_mutation_suite(
    repo_root: Path,
    target_rel: str,
    test_cmd: str,
    jobs: int = 4,
    timeout_sec: float = 20.0,
    max_mutants: int = 0,
    k_runs: int = 1,
    lines_filter=None,
    only: set | None = None,
    deadline: float | None = None,
) -> dict:
  """Scores the tests. `only` limits the run to these mutants (see `site_key`). No mutant is started
  after `deadline` (time.monotonic()); those left are listed as `unchecked` and not scored."""
  target_abs = (repo_root / target_rel).resolve()
  source = target_abs.read_text(encoding="utf-8")
  mutants = _collect_mutant_sites(source, max_mutants=max_mutants, lines_filter=lines_filter)
  if only is not None:
    mutants = [m for m in mutants if (m.line, m.col, m.kind, m.description) in only]

  started = time.monotonic()
  with tempfile.TemporaryDirectory(prefix="py-pit-base-") as base_tmp:
    base_dir = Path(base_tmp) / "repo"
    _copy_repo_for_worker(repo_root, base_dir)
    baseline_status, baseline_runs, readers = _check_baseline(
        base_dir, target_rel, source, test_cmd, timeout_sec, k_runs)

  if baseline_status != "PASS":
    return {
        "target": target_rel,
        "verdict": "block",
        "baseline_status": baseline_status,
        "baseline_runs": baseline_runs,
        "source_readers": readers,
        "total": len(mutants),
        "killed": 0,
        "timeout": 0,
        "survived": len(mutants),
        "flaky": 0,
        "score_bps": 0,
        "elapsed_s": round(time.monotonic() - started, 3),
        "mutants": [],
    }

  stop = threading.Event()

  def _eval_chunk(chunk):
    out = []
    with tempfile.TemporaryDirectory(prefix="py-pit-w-") as wtmp:
      wdir = Path(wtmp) / "repo"
      _copy_repo_for_worker(repo_root, wdir)
      wtarget = wdir / target_rel
      for m in chunk:
        if stop.is_set() or (deadline is not None and time.monotonic() >= deadline):
          break
        wtarget.write_text(m.mutated_source, encoding="utf-8")
        statuses = [_run_test_cmd(wdir, test_cmd, timeout_sec) for _ in range(max(1, k_runs))]
        label = classify_k_runs(statuses)
        out.append({
            "id": m.mutant_id,
            "kind": m.kind,
            "line": m.line,
            "col": m.col,
            "description": m.description,
            "runs": statuses,
            "stability": label,
            "status": statuses[0],
        })
      wtarget.write_text(source, encoding="utf-8")
    return out

  worker_count = max(1, min(jobs, len(mutants) or 1))
  chunks = [mutants[i::worker_count] for i in range(worker_count)]
  results = []
  with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
    try:
      for part in pool.map(_eval_chunk, chunks):
        results.extend(part)
    except BaseException:
      stop.set()  # leaving the pool waits for the workers: let them finish only the current mutant
      raise
  results.sort(key=lambda r: r["id"])

  done = {r["id"] for r in results}
  killed = sum(1 for r in results if r["stability"] == "KILLED_CONFIRMED" and r["status"] == "KILLED")
  timeout = sum(1 for r in results if r["stability"] == "KILLED_CONFIRMED" and r["status"] == "TIMEOUT")
  survived = sum(1 for r in results if r["stability"] == "SURVIVED_CONFIRMED")
  flaky = sum(1 for r in results if r["stability"] == "FLAKY_SUSPECT")
  total = len(results)
  score_bps = 10000 if total == 0 else int(((killed + timeout) * 10000) // total)
  verdict = "warn" if flaky > 0 else "pass"
  return {
      "target": target_rel,
      "verdict": verdict,
      "baseline_status": "PASS",
      "k_runs": k_runs,
      "total": total,
      "killed": killed,
      "timeout": timeout,
      "survived": survived,
      "flaky": flaky,
      "score_bps": score_bps,
      "score_pct": round(score_bps / 100.0, 2),
      "elapsed_s": round(time.monotonic() - started, 3),
      "survivors": [r for r in results if r["stability"] == "SURVIVED_CONFIRMED"],
      "flaky_mutants": [r for r in results if r["stability"] == "FLAKY_SUSPECT"],
      "unchecked": [{"line": m.line, "col": m.col, "kind": m.kind, "description": m.description}
                    for m in mutants if m.mutant_id not in done],
      "mutants": results,
  }


def format_markdown(report: dict) -> str:
  lines = [
      f"# py_pit Mutation Report: `{report['target']}`",
      "",
      f"- Verdict: `{report['verdict']}` (baseline: `{report['baseline_status']}`, K={report.get('k_runs', 1)})",
      f"- Score: **{report['score_bps']} bps ({report.get('score_pct', 0.0):.2f}%)**",
      f"- Mutants: total={report['total']}, killed={report['killed']}, timeout={report['timeout']}, "
      f"survived={report['survived']}, flaky={report['flaky']}",
      f"- Elapsed: {report['elapsed_s']}s",
  ]
  survivors = report.get("survivors") or []
  if survivors:
    lines += ["", "## Survivors (top 20)"]
    for s in survivors[:20]:
      lines.append(f"- L{s['line']}:{s['col']} `{s['kind']}` `{s['description']}`")
  return "\n".join(lines) + "\n"


def _parse_lines(spec: str):
  if not spec:
    return None
  out = set()
  for part in spec.split(","):
    part = part.strip()
    if not part:
      continue
    if "-" in part:
      lo, hi = part.split("-", 1)
      out.update(range(int(lo), int(hi) + 1))
    else:
      out.add(int(part))
  return out


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--repo", default=".", help="repository root")
  ap.add_argument("--target", required=True, help="target Python file relative to --repo")
  ap.add_argument("--test-cmd", required=True, help="test command run inside worker copy")
  ap.add_argument("--jobs", type=int, default=4)
  ap.add_argument("--timeout", type=float, default=20.0)
  ap.add_argument("--max-mutants", type=int, default=0)
  ap.add_argument("--k-runs", type=int, default=1, help="K repeated runs per mutant for flaky detection")
  ap.add_argument("--lines", default="", help="optional line filter e.g. 10-80,120")
  ap.add_argument("--min-score-bps", type=int, default=8000)
  ap.add_argument("--json-out", default="")
  ap.add_argument("--md-out", default="")
  args = ap.parse_args(argv)

  report = run_mutation_suite(
      repo_root=Path(args.repo).resolve(),
      target_rel=args.target,
      test_cmd=args.test_cmd,
      jobs=args.jobs,
      timeout_sec=args.timeout,
      max_mutants=args.max_mutants,
      k_runs=args.k_runs,
      lines_filter=_parse_lines(args.lines),
  )
  if args.json_out:
    p = Path(args.json_out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
  if args.md_out:
    p = Path(args.md_out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(format_markdown(report), encoding="utf-8")

  print(
      f"[py_pit] target={report['target']} verdict={report['verdict']} baseline={report['baseline_status']} "
      f"score={report['score_bps']}bps ({report.get('score_pct', 0.0):.2f}%) "
      f"total={report['total']} killed={report['killed']} timeout={report['timeout']} "
      f"survived={report['survived']} flaky={report['flaky']} elapsed={report['elapsed_s']}s"
  )
  if report["verdict"] == "block":
    for reader in report["source_readers"]:
      print(f"[py_pit] {reader} reads the source of {report['target']}: test its behaviour instead", file=sys.stderr)
    return 2
  if report["score_bps"] < args.min_score_bps:
    print(f"[py_pit] FAIL: score {report['score_bps']} bps < min {args.min_score_bps} bps", file=sys.stderr)
    return 1
  return 0


if __name__ == "__main__":
  proc_tree.exit_on_signals()
  sys.exit(main())
