#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Stdio MCP server that tells the improvement agent which mutants its tests still miss.

One tool, `surviving_mutants`, runs the tests of the agent's worktree with the same scorer that
judges the round. The first call checks the mutants that survived the baseline, later calls only
those that are still alive, and all of them again once none is left. pele_improve_loop.py starts it from its own checkout, so the agent's
changes to the worktree cannot change the scorer. Python stdlib only.

Usage: pit_mcp.py CONFIG.json, with the keys worktree, target, test_cmd, max_mutants, survivors, work_s.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proc_tree  # noqa: E402
import py_pit  # noqa: E402

CALL_BUDGET_S = 100  # stop starting mutants after this long ...
CALL_TIMEOUT_MS = 200_000  # ... so that the answer arrives before alien-harness gives up
JOBS = max(2, min(4, (os.cpu_count() or 2) // 4))
STOP = ("Time is up: do not add anything else. Delete every helper file you created, make sure that the tests and ruff pass, "
        "and finish.")
MAX_LISTED = 60


class SurvivorCheck:
  def __init__(self, config: dict):
    self.worktree = Path(config["worktree"])
    self.target = config["target"]
    self.test_cmd = config["test_cmd"]
    self.max_mutants = config["max_mutants"]
    self.stop_at = time.monotonic() + config["work_s"]  # the agent is killed some time after this
    self.source = self._read()
    self.alive = {py_pit.site_key(s) for s in config["survivors"]}
    self.all_checked_with = None  # the tests for which everything outside `alive` is known to be caught

  def _test_files(self) -> list[bytes]:
    return [(self.worktree / word).read_bytes() for word in self.test_cmd.split() if (self.worktree / word).is_file()]

  def _read(self) -> str:
    return (self.worktree / self.target).read_text(encoding="utf-8")

  def run(self) -> dict:
    left = self.stop_at - time.monotonic()
    if left <= 0:
      return {"next": STOP}
    out = self._check(time.monotonic() + min(left, CALL_BUDGET_S))
    left = self.stop_at - time.monotonic()
    out["next"] = f"{left / 60:.1f} minutes left for more edits." if left > 30 else STOP
    return out

  def _check(self, deadline: float) -> dict:
    source = self._read()
    if source != self.source:  # the agent changed the module: the old positions mean nothing
      self.source, self.alive, self.all_checked_with = source, set(), None

    def suite(only):
      return py_pit.run_mutation_suite(
          self.worktree, self.target, self.test_cmd, jobs=JOBS, timeout_sec=20.0, max_mutants=self.max_mutants,
          only=only, deadline=deadline)
    tests = self._test_files()
    everything = not self.alive
    rep = suite(self.alive or None)
    clean = rep["baseline_status"] == "PASS" and not (rep["survivors"] or rep["flaky_mutants"] or rep["unchecked"])
    if clean and not everything and self.all_checked_with != tests and time.monotonic() < deadline:
      everything = True
      rep = suite(None)  # an edit may have removed what caught the others
    if rep["baseline_status"] == "TESTS_READ_SOURCE_TEXT":
      return {"error": "a test reads the source text of the module; test its behaviour instead", "where": rep["source_readers"]}
    if rep["baseline_status"] != "PASS":
      return {"error": "the tests fail or time out on the correct code; fix them first"}
    if everything:
      self.all_checked_with = tests
    elif self.all_checked_with != tests:  # `alive` no longer belongs to one version of the tests
      self.all_checked_with = None
    missed = rep["survivors"] + rep["flaky_mutants"]
    self.alive = {py_pit.site_key(r) for r in missed + rep["unchecked"]}
    lines = source.split("\n")
    out = {} if missed or self.alive or self.all_checked_with == tests else {
        "note": "Call again: there was no time to check the mutants caught earlier again."}
    return out | {
        "still_missed": len(missed),
        "not_checked_in_time": len(rep["unchecked"]),
        "mutants": [f"L{r['line']}:{r['col']} {r['kind']} {r['description']} | {lines[r['line'] - 1].strip()[:140]}"
                    for r in missed[:MAX_LISTED]],
    }

  def answer(self, msg: dict) -> dict | None:
    """The JSON-RPC answer to `msg`, or None for a notification."""
    if "id" not in msg:
      return None
    method = msg.get("method")
    if method == "initialize":
      result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                "serverInfo": {"name": "py-pit", "version": "1"}}
    elif method == "tools/list":
      result = {"tools": [{
          "name": "surviving_mutants",
          "description": f"Runs the current tests against each fault (mutant) in {self.target} that they have missed so far, "
                         "and returns the ones still missed, with line and code. Once none is left, it checks all of them again. Call it after each edit of the tests.",
          "inputSchema": {"type": "object", "properties": {}},
      }]}
    elif method == "tools/call" and (msg.get("params") or {}).get("name") == "surviving_mutants":
      try:
        out = self.run()
      except Exception as exc:  # most likely a broken edit: tell the agent, keep serving
        out = {"error": f"{type(exc).__name__}: {exc}"}
      result = {"content": [{"type": "text", "text": json.dumps(out)}], "isError": "error" in out}
    else:
      return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"unknown method or tool: {method}"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def main(argv=None) -> int:
  config_path = (sys.argv[1:] if argv is None else argv)[0]
  check = SurvivorCheck(json.loads(Path(config_path).read_text(encoding="utf-8")))
  for line in sys.stdin:
    if line.strip():
      answer = check.answer(json.loads(line))
      if answer is not None:
        print(json.dumps(answer), flush=True)
  return 0


if __name__ == "__main__":
  proc_tree.exit_on_signals()
  sys.exit(main())
