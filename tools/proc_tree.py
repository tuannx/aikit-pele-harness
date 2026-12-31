#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""`subprocess.run` replacement that cleans up everything it started when it stops early.

`subprocess.run(timeout=...)` kills only the process it started. alien-harness runs each shell
command in a session of its own and keeps that command's timer to itself, so killing just
alien-harness left its commands running forever, some at 100% CPU. A process-group kill does not
reach other sessions either, so this walks the whole tree. Python stdlib only.

One case cannot be seen from outside: a background process whose parent and whole session leader
have already exited has no link left to the tree. alien-harness kills each command's group itself
when that command ends, so its commands leave none behind unless they start a session of their own.
"""
import os
import signal
import subprocess
import sys


def _parse_ps(text: str) -> list[tuple[int, int, int]]:
  """(pid, ppid, pgid) rows from `ps -o pid=,ppid=,pgid=` output."""
  rows = []
  for line in text.splitlines():
    fields = line.split()
    if len(fields) == 3 and all(f.isdigit() for f in fields):
      rows.append((int(fields[0]), int(fields[1]), int(fields[2])))
  return rows


def _parse_stat(text: str) -> tuple[int, int, int]:
  """(pid, ppid, pgid) from /proc/<pid>/stat. The name in parentheses may hold spaces or ')'."""
  _state, ppid, pgid = text.rpartition(")")[2].split()[:3]
  return int(text.split(" ", 1)[0]), int(ppid), int(pgid)


def _processes() -> list[tuple[int, int, int]]:
  """(pid, ppid, pgid) of every visible process. Raises OSError or SubprocessError if unknown."""
  if os.path.exists("/proc/self/stat"):
    rows = []
    for name in os.listdir("/proc"):
      if name.isdigit():
        try:
          with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
            rows.append(_parse_stat(f.read()))
        except (OSError, ValueError):
          continue  # it exited in the meantime
    return rows
  return _parse_ps(subprocess.run(
      ["ps", "-axo", "pid=,ppid=,pgid="], capture_output=True, text=True, timeout=10, check=True).stdout)


def _members(root: int, rows: list[tuple[int, int, int]]) -> set[int]:
  """`root`, its descendants, and all processes in a group that one of them leads.

  The group rule finds children whose own parent has exited. A group is named after the process
  that created it, so this can never pull in the caller's group.
  """
  found = {root}
  while True:
    more = {pid for pid, ppid, pgid in rows if pid not in found and (ppid in found or pgid in found)}
    if not more:
      return found
    found |= more


def _signal(pid: int, sig: int, send=os.kill) -> None:
  try:
    send(pid, sig)
  except (ProcessLookupError, PermissionError):
    pass


def kill_tree(root: int) -> None:
  """Kills `root` and everything `_members` can link to it, in any session.

  `root` must be a child of this process started with `start_new_session=True` and not yet waited
  for, so its pid cannot belong to anything else.
  """
  # A second Ctrl-C or SIGTERM must wait: commands in other sessions are lost if the search is cut
  # short. `ps` inherits the mask, so it is safe from the signal too.
  held = signal.pthread_sigmask(signal.SIG_BLOCK, ())
  stopped = {root}
  try:
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGHUP})
    # Stop first, kill later: a stopped process can neither start new children nor exit and orphan them.
    _signal(root, signal.SIGSTOP)
    while True:
      new = _members(root, _processes()) - stopped
      if not new:
        break
      stopped |= new
      for pid in new:
        _signal(pid, signal.SIGSTOP)
  except (OSError, subprocess.SubprocessError) as exc:
    print(f"proc_tree: cannot list processes ({exc}); commands in other sessions may keep running",
          file=sys.stderr)
  finally:
    # Whatever went wrong above, or the stopped processes would stay stopped forever.
    _signal(root, signal.SIGKILL, os.killpg)
    for pid in stopped:
      _signal(pid, signal.SIGKILL)
    signal.pthread_sigmask(signal.SIG_SETMASK, held)


def run(cmd, *, timeout: float, input: str | None = None, cwd: str | None = None,
        shell: bool = False) -> subprocess.CompletedProcess:
  """Like `subprocess.run(cmd, capture_output=True, text=True, ...)`, but stops the whole tree.

  Raises `subprocess.TimeoutExpired` on timeout, after everything has been killed. The tree is
  also killed when this call is interrupted by Ctrl-C. Scripts should call `exit_on_signals()` so
  that SIGTERM and SIGHUP do the same: the child is in a session of its own and does not get them.
  """
  proc = subprocess.Popen(
      cmd, cwd=cwd, shell=shell, text=True, start_new_session=True,
      stdin=None if input is None else subprocess.PIPE,
      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
  )
  try:
    out, err = proc.communicate(input, timeout=timeout)
  except BaseException:
    try:
      if proc.returncode is None:
        try:
          kill_tree(proc.pid)
        except (KeyboardInterrupt, SystemExit):
          kill_tree(proc.pid)  # a signal that was already pending cut the first try short
          raise
      else:
        # Already waited for, so the pid itself may be reused, but not while its group has members.
        _signal(proc.pid, signal.SIGKILL, os.killpg)
    finally:
      for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
          try:
            stream.close()
          except OSError:
            pass
      proc.wait()
    raise
  return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def exit_on_signals() -> None:
  """Turns SIGTERM and SIGHUP into SystemExit, so `finally` blocks and `run` can clean up.

  Call it from the main thread of a script. An ignored signal (nohup) stays ignored.
  """
  def leave(sig, _frame):
    raise SystemExit(128 + sig)

  for sig in (signal.SIGTERM, signal.SIGHUP):
    if signal.getsignal(sig) == signal.SIG_DFL:
      signal.signal(sig, leave)
