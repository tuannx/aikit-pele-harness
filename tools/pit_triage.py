#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Scripted PIT survivor triage helper for autonomous improvement rounds.

Pre-extracts exact enclosing function names and ±6-line source snippets around
surviving py_pit mutants so the improvement agent can jump straight to surgical
edits in 2-4 tool calls instead of spending 15+ turns scanning 1,000-line files.
"""
import ast
from pathlib import Path


def _enclosing_func(tree: ast.AST, line: int) -> str:
  best = "<module>"
  for node in ast.walk(tree):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
      start = getattr(node, "lineno", 0)
      end = getattr(node, "end_lineno", start)
      if start <= line <= end:
        best = node.name
  return best


def build_survivor_context(
    repo_root: Path,
    target_rel: str,
    survivors: list[dict],
    *,
    limit: int = 6,
    radius: int = 5,
) -> str:
  """Returns compact line-numbered source snippets for top surviving mutants."""
  src_path = Path(repo_root) / target_rel
  if not survivors or not src_path.is_file():
    return "  (no surviving mutants)"
  lines = src_path.read_text(encoding="utf-8", errors="replace").splitlines()
  try:
    tree = ast.parse("\n".join(lines))
  except SyntaxError:
    tree = ast.Module(body=[], type_ignores=[])

  blocks = []
  seen_lines = set()
  for s in survivors:
    ln = int(s.get("line") or 0)
    if ln <= 0 or ln in seen_lines:
      continue
    seen_lines.add(ln)
    fn = _enclosing_func(tree, ln)
    lo = max(1, ln - radius)
    hi = min(len(lines), ln + radius)
    snippet = "\n".join(
        f"    {'>' if i == ln else ' '} {i:4d}: {lines[i - 1]}"
        for i in range(lo, hi + 1)
    )
    blocks.append(
        f"  - {target_rel}:{ln} in `{fn}` [{s.get('kind', '?')}] {s.get('description', '')}\n{snippet}"
    )
    if len(blocks) >= limit:
      break
  return "\n".join(blocks)
