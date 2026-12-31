#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Fail-closed PreToolUse / PostToolUse hook guard for alien-harness.

Implements herdr-jev verifier-taint protection + aikit-pele-harness AGENTS.md rules:
- Exit code 2 = unconditional deny (alien-harness fail-closed hook contract).
- Blocks secrets, competition data writes, taskbridge.py edits, and verifier taint.
"""
import ast
import json
import os
import re
import sys

SECRET_RE = re.compile(
    r"AIza[0-9A-Za-z_-]{20,}|\bhf_[A-Za-z0-9]{20,}|\bsk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
)
FORBIDDEN_PATHS = (
    "taskbridge.py",
    ".env",
    "artifacts/",
    "dev-tasks/",
)


def _deny(reason: str):
  sys.stdout.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")
  sys.stdout.flush()
  sys.exit(2)


def _allow(note: str = ""):
  out = {"decision": "allow"}
  if note:
    out["message"] = note
  sys.stdout.write(json.dumps(out) + "\n")
  sys.stdout.flush()
  sys.exit(0)


def check_pre(payload: dict):
  tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
  args = payload.get("tool_input") or payload.get("arguments") or {}
  if isinstance(args, str):
    try:
      args = json.loads(args)
    except ValueError:
      args = {"raw": args}
  raw_text = json.dumps(args)
  if SECRET_RE.search(raw_text):
    _deny("secret-like token detected in tool arguments (AGENTS.md #2)")

  # Strip only a leading "./" (never a leading dot: ".env" and
  # ".arcade-attest/..." must keep their dot so the guards below can match).
  path = str(args.get("path") or args.get("file_path") or "")
  while path.startswith("./"):
    path = path[2:]
  path = path.lstrip("/")
  if tool_name in ("write", "edit", "write_file", "edit_file") and path:
    for bad in FORBIDDEN_PATHS:
      if path == bad or path.startswith(bad) or path.endswith("/" + bad):
        _deny(f"modification to protected path '{path}' blocked by repo hook")
    if path == ".arcade-attest/decision-record.json":
      content = str(args.get("content") or args.get("new_text") or "")
      if "no_new_smells" not in content and content:
        _deny("verifier taint: cannot weaken .arcade-attest/decision-record.json")

  if tool_name == "bash":
    cmd = str(args.get("command") or "")
    if re.search(r"\bgit\s+push\b.*\b(main|master)\b", cmd):
      _deny("direct push to main/master blocked (AGENTS.md #5: open PR / branch)")
    if re.search(r"\bkaggle\s+competitions\s+submit\b", cmd):
      _deny("Kaggle submission blocked without explicit owner GO (AGENTS.md #6)")

  _allow()


def check_post(payload: dict):
  tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
  args = payload.get("tool_input") or payload.get("arguments") or {}
  if isinstance(args, str):
    try:
      args = json.loads(args)
    except ValueError:
      args = {}
  path = str(args.get("path") or args.get("file_path") or "")
  if tool_name in ("write", "edit", "write_file", "edit_file") and path.endswith(".py") and os.path.isfile(path):
    try:
      ast.parse(open(path, encoding="utf-8").read(), filename=path)
    except SyntaxError as exc:
      _deny(f"PostToolUse syntax error in {path} line {exc.lineno}: {exc.msg}")
  _allow()


def main():
  mode = "--pre" if "--pre" in sys.argv else "--post"
  raw = sys.stdin.read().strip()
  try:
    payload = json.loads(raw) if raw else {}
  except ValueError:
    payload = {}
  if not isinstance(payload, dict):
    payload = {}
  if mode == "--pre":
    check_pre(payload)
  else:
    check_post(payload)


if __name__ == "__main__":
  main()
