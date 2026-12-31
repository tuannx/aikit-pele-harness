#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""`subprocess.run` replacement that leaves no process behind when it stops early.

`subprocess.run(timeout=...)` kills only the process it started. alien-harness runs each shell
command in a session of its own and keeps that command's timer to itself, so killing just
alien-harness left its commands running forever, some at 100% CPU. A process-group kill does not
reach other sessions either, so this walks the whole tree. Python stdlib only.
"""
import os
import signal
import subprocess


def _children(ps_text: str) -> dict[int, list[int]]:
  """Maps each parent pid to its children, from `ps -o pid=,ppid=` output."""
  tree: dict[int, list[int]] = {}
  for line in ps_text.splitlines():
    fields = line.split()
    if len(fields) == 2 and all(f.isdigit() for f in fields):
      tree.setdefault(int(fields[1]), []).append(int(fields[0]))
  return tree


def descendants(root: int) -> list[int]:
  """Pids below `root`, parents before children. Empty when `ps` is unavailable."""
  try:
    text = subprocess.run(
        ["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10
    ).stdout
  except (OSError, subprocess.SubprocessError):
    return []
  tree = _children(text)
  found: list[int] = []
  todo = [root]
  while todo:
    kids = tree.get(todo.pop(0), [])
    found.extend(kids)
    todo.extend(kids)
  return found


def _signal(pid: int, sig: int) -> None:
  try:
    os.kill(pid, sig)
  except (ProcessLookupError, PermissionError):
    pass


def kill_tree(root: int) -> None:
  """Kills `root`, everything below it in any session, and what is left of its process group.

  `root` must be a child of this process started with `start_new_session=True` and not yet waited
  for, so its pid cannot belong to anything else.
  """
  # Stop first, kill later: a stopped process can neither start new children nor exit and orphan them.
  _signal(root, signal.SIGSTOP)
  stopped = {root}
  while True:
    new = [pid for pid in descendants(root) if pid not in stopped]
    if not new:
      break
    for pid in new:
      _signal(pid, signal.SIGSTOP)
    stopped.update(new)
  for pid in stopped:
    _signal(pid, signal.SIGKILL)
  try:
    os.killpg(root, signal.SIGKILL)
  except (ProcessLookupError, PermissionError):
    pass


def run(cmd, *, timeout: float, input: str | None = None, cwd: str | None = None,
        shell: bool = False) -> subprocess.CompletedProcess:
  """Like `subprocess.run(cmd, capture_output=True, text=True, ...)`, but stops the whole tree.

  Raises `subprocess.TimeoutExpired` on timeout, after everything has been killed. The tree is
  also killed when this call is interrupted, for example by Ctrl-C.
  """
  proc = subprocess.Popen(
      cmd, cwd=cwd, shell=shell, text=True, start_new_session=True,
      stdin=None if input is None else subprocess.PIPE,
      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
  )
  try:
    out, err = proc.communicate(input, timeout=timeout)
  except BaseException:
    kill_tree(proc.pid)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
      if stream is not None:
        try:
          stream.close()
        except OSError:
          pass
    proc.wait()
    raise
  return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
