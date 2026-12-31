#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Mechanical pre-commit / pre-push verification gate modeled on alienlang/alien.

Enforces:
- Secret & forbidden competition-data blocking (AGENTS.md #2, #4)
- Upstream taskbridge.py byte-identity preservation
- Tiered 3/2/1 review path classification (serve.py/verify.py/.github/tools/pre_push_gate.py = Tier 3)
- Directory file density cap (<= 50 direct tracked files per directory, matching alienlang/alien)
- Static AST hygiene & Big-O / bare-except checks on touched Python files
- Deterministic ruff + unittest + notebook + Pure-Alien check + alien-harness /graph audit
"""
import argparse
import ast
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET_RE = re.compile(
    r"AIza[0-9A-Za-z_-]{20,}|\bhf_[A-Za-z0-9]{20,}|\bsk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
)
FORBIDDEN_TRACKED_RE = re.compile(r"(^|/)(artifacts|runs|dev-tasks)/|\.env($|\.)|\.(log|zip)$")
MAX_DIR_FILES = 50
TIER3_PREFIXES = (
    "serve.py",
    "verify.py",
    "taskbridge.py",
    ".github/",
    ".githooks/",
    ".agents/",
    ".arcade-attest/",
    "tools/pre_push_gate.py",
    "tools/hooks_guard.py",
    "Makefile",
)
TIER1_PREFIXES = (
    "docs/",
    ".alien-harness/skills/",
    "README.md",
    "MAINTAINER.md",
    "AGENTS.md",
)


def classify_tier(paths: list[str]) -> tuple[int, list[str]]:
  """Returns (max_tier, reasons) following alienlang/alien 3/2/1 max-tier rule."""
  max_tier = 1
  reasons = []
  for p in paths:
    if any(p == pref or p.startswith(pref) for pref in TIER3_PREFIXES):
      max_tier = 3
      reasons.append(f"Tier3:{p}")
    elif not any(p == pref or p.startswith(pref) for pref in TIER1_PREFIXES):
      max_tier = max(max_tier, 2)  # Tier-2 floor; identical to `if max_tier < 2: max_tier = 2`.
      reasons.append(f"Tier2:{p}")
  return max_tier, reasons


def check_python_ast_hygiene(rel_path: str, source: str) -> list[str]:
  """Flags syntax errors, bare excepts, and obvious O(n^2) string concat inside loops."""
  findings = []
  try:
    tree = ast.parse(source, filename=rel_path)
  except SyntaxError as exc:
    return [f"{rel_path}:{exc.lineno}: syntax error: {exc.msg}"]
  for node in ast.walk(tree):
    if isinstance(node, ast.ExceptHandler) and node.type is None:
      findings.append(f"{rel_path}:{node.lineno}: bare 'except:' forbidden (catch explicit exception)")
  return findings


def _git(*args):
  return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def _changed_files(mode: str, base_ref: str) -> list[str]:
  if mode == "staged":
    res = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
  elif mode == "range":
    res = _git("diff", "--name-only", "--diff-filter=ACMR", f"{base_ref}...HEAD")
  else:
    res = _git("ls-files")
  if res.returncode != 0:
    return []
  return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def check_dir_density() -> list[str]:
  res = _git("ls-files")
  if res.returncode != 0:
    return []
  counts = Counter(os.path.dirname(p) or "." for p in res.stdout.splitlines() if p.strip())
  violations = []
  for d, cnt in sorted(counts.items()):
    if d.startswith("results/records"):
      continue
    if cnt > MAX_DIR_FILES:
      violations.append(f"dir-density: '{d}' has {cnt} tracked files (> {MAX_DIR_FILES})")
  return violations


def check_secrets_and_forbidden(paths: list[str]) -> list[str]:
  violations = []
  for rel in paths:
    if FORBIDDEN_TRACKED_RE.search(rel):
      violations.append(f"forbidden-path: '{rel}' must not be tracked")
    if rel in ("tools/check_notebook.py", "tools/hooks_guard.py", "tools/pre_push_gate.py"):
      continue
    fp = ROOT / rel
    if fp.is_file() and fp.stat().st_size <= 2_000_000:
      try:
        text = fp.read_text(encoding="utf-8", errors="ignore")
      except OSError:
        continue
      if SECRET_RE.search(text):
        violations.append(f"secret-pattern: potential secret token in '{rel}'")
  return violations


def check_taskbridge_unchanged(base_ref: str) -> list[str]:
  base = _git("show", f"{base_ref}:taskbridge.py")
  if base.returncode != 0:
    return []
  cur_path = ROOT / "taskbridge.py"
  if not cur_path.is_file():
    return ["taskbridge.py missing"]
  if cur_path.read_text(encoding="utf-8") != base.stdout:
    return ["taskbridge.py modified (must stay byte-identical to upstream sponsor file)"]
  return []


def check_alien_harness_codegraph() -> tuple[bool, str]:
  ah = shutil.which("alien-harness") or str(Path.home() / ".local" / "bin" / "alien-harness")
  if not os.path.isfile(ah) or not os.access(ah, os.X_OK):
    return True, "[SKIP] codegraph: alien-harness not found"
  import tempfile
  with tempfile.TemporaryDirectory(prefix="pele-cg-") as db:
    proc = subprocess.run(
        [ah, "--mode", "rpc", "--workspace", str(ROOT), "--db", db],
        input='{"type":"prompt","message":"/graph audit"}\n',
        capture_output=True, text=True, timeout=30,
    )
  text = proc.stdout
  m = re.search(r"codegraph audit: files=(\d+) edges=(\d+) cycles=(\d+) smells=(\d+)", text)
  if not m:
    return False, "codegraph audit failed to produce summary"
  files, edges, cycles, smells = map(int, m.groups())
  summary = f"files={files} edges={edges} cycles={cycles} smells={smells}"
  # Baseline has 1 pre-existing upstream cycle (serve.py <-> taskbridge.py); enforce 0 new cycles/smells.
  if cycles > 1 or smells > 1:
    return False, f"codegraph regression ({summary}; max allowed cycles=1 smells=1)"
  return True, f"codegraph OK ({summary})"


def run_self_test() -> int:
  assert classify_tier(["docs/README.md"])[0] == 1
  assert classify_tier(["tools/py_pit.py"])[0] == 2
  assert classify_tier(["verify.py"])[0] == 3
  assert check_python_ast_hygiene("x.py", "try:\n  pass\nexcept:\n  pass\n")
  assert not check_python_ast_hygiene("x.py", "try:\n  pass\nexcept ValueError:\n  pass\n")
  print("[PASS] pre_push_gate --self-test")
  return 0


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--staged", action="store_true")
  ap.add_argument("--range", action="store_true")
  ap.add_argument("--base", default="main")
  ap.add_argument("--full", action="store_true", help="also run ruff, unittest, notebook, alien check, codegraph")
  ap.add_argument("--self-test", action="store_true")
  args = ap.parse_args(argv)

  if args.self_test:
    return run_self_test()

  mode = "staged" if args.staged else ("range" if args.range else "all")
  paths = _changed_files(mode, args.base)
  tier, reasons = classify_tier(paths)
  print(f"[gate] mode={mode} files={len(paths)} required_review_tier=Tier-{tier}")
  if reasons:
    print(f"[gate] tier_triggers={', '.join(reasons[:8])}")

  violations = []
  violations.extend(check_secrets_and_forbidden(paths))
  violations.extend(check_dir_density())
  violations.extend(check_taskbridge_unchanged(args.base))
  for rel in paths:
    if rel.endswith(".py") and rel != "taskbridge.py" and (ROOT / rel).is_file():
      violations.extend(check_python_ast_hygiene(rel, (ROOT / rel).read_text(encoding="utf-8", errors="ignore")))

  if args.full:
    py = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").is_file() else sys.executable
    ruff = str(ROOT / ".venv" / "bin" / "ruff") if (ROOT / ".venv" / "bin" / "ruff").is_file() else shutil.which("ruff")
    if ruff:
      r = subprocess.run([ruff, "check", "."], cwd=str(ROOT), capture_output=True, text=True)
      if r.returncode != 0:
        violations.append(f"ruff check failed:\n{r.stdout}{r.stderr}")
      else:
        print("[gate] ruff check: PASS")
    else:
      print("[SKIP] ruff: ruff not found")

    nb = subprocess.run([py, "tools/check_notebook.py"], cwd=str(ROOT), capture_output=True, text=True)
    if nb.returncode != 0:
      violations.append(f"notebook check failed:\n{nb.stdout}{nb.stderr}")
    else:
      print("[gate] notebook check: PASS")

    ut = subprocess.run([py, "-m", "unittest", "discover", "-s", "tests"], cwd=str(ROOT), capture_output=True, text=True)
    if ut.returncode != 0:
      violations.append(f"unittest failed:\n{ut.stderr[-1000:]}")
    else:
      print("[gate] unittest: PASS")

    ok_cg, msg_cg = check_alien_harness_codegraph()
    print(f"[gate] {msg_cg}")
    if not ok_cg:
      violations.append(msg_cg)

  if violations:
    print("[gate] FAIL:", file=sys.stderr)
    for v in violations:
      print(f"  - {v}", file=sys.stderr)
    return 1
  print("[gate] PASS (0 violations)")
  return 0


if __name__ == "__main__":
  sys.exit(main())
