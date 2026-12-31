# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Tests for tools/proc_tree.py: a stopped run must leave no process behind."""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import proc_tree  # noqa: E402
import py_pit  # noqa: E402

# Same shape as the real leak: a runner starts a shell in a session of its own that ignores
# SIGTERM, and that shell runs a test stuck in an endless loop. Each one records its pid.
RUNNER = """
import os, subprocess, sys, time
d = sys.argv[1]
spin = f"import os; open({d!r} + '/spin', 'w').write(str(os.getpid()))\\nwhile True: pass"
sh = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; \\"$0\\" -c \\"$1\\"; true", sys.executable, spin],
                      start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(d + "/shell", "w").write(str(sh.pid))
print("started", flush=True)
time.sleep(60)
"""


def alive(pid: int, wait_sec: float = 0.0) -> bool:
  """Whether `pid` still exists, giving it up to `wait_sec` to disappear."""
  end = time.monotonic() + wait_sec
  while True:
    try:
      os.kill(pid, 0)
    except ProcessLookupError:
      return False
    except PermissionError:
      return True
    if time.monotonic() >= end:
      return True
    time.sleep(0.02)


class ProcTreeTests(unittest.TestCase):

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    self.addCleanup(self._kill_leftovers)

  def _pid(self, name):
    path = self.dir / name
    end = time.monotonic() + 10
    while time.monotonic() < end:
      text = path.read_text() if path.exists() else ""
      if text:
        return int(text)
      time.sleep(0.02)
    self.fail(f"{name} did not start")

  def _kill_leftovers(self):
    for path in self.dir.glob("*"):
      if path.read_text().isdigit():
        try:
          os.kill(int(path.read_text()), signal.SIGKILL)
        except ProcessLookupError:
          pass

  def _assert_all_gone(self):
    for name in ("shell", "spin"):
      self.assertFalse(alive(self._pid(name), wait_sec=5), f"{name} is still running")

  def test_timeout_kills_commands_in_other_sessions(self):
    with self.assertRaises(subprocess.TimeoutExpired):
      proc_tree.run([sys.executable, "-c", RUNNER, str(self.dir)], timeout=2)
    self._assert_all_gone()

  def test_interrupt_kills_the_tree(self):
    def interrupt_when_running():
      self._pid("spin")
      signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    self.addCleanup(signal.signal, signal.SIGINT, old)
    threading.Thread(target=interrupt_when_running, daemon=True).start()
    with self.assertRaises(KeyboardInterrupt):
      proc_tree.run([sys.executable, "-c", RUNNER, str(self.dir)], timeout=30)
    self._assert_all_gone()

  def test_py_pit_timeout_kills_the_test_not_only_its_shell(self):
    (self.dir / "stuck.py").write_text(
        "import os\nopen('spin', 'w').write(str(os.getpid()))\nwhile True: pass\n", encoding="utf-8")
    started = time.monotonic()
    status = py_pit._run_test_cmd(self.dir, f"{sys.executable} stuck.py; true", 2)
    self.assertEqual(status, "TIMEOUT")
    self.assertLess(time.monotonic() - started, 10)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))

  def test_background_child_of_a_finished_leader_is_killed(self):
    # The shell exits at once; its child keeps stdout open, so the run lasts until the timeout.
    with self.assertRaises(subprocess.TimeoutExpired):
      proc_tree.run(f"sleep 60 & echo $! > {self.dir}/spin", shell=True, timeout=1)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))

  def test_normal_run_matches_subprocess_run(self):
    done = proc_tree.run(["/bin/sh", "-c", "cat; echo bad >&2; pwd; exit 3"], input="hi\n",
                         cwd=str(self.dir), timeout=10)
    self.assertEqual((done.returncode, done.stderr), (3, "bad\n"))
    self.assertEqual(done.stdout.splitlines()[0], "hi")
    self.assertEqual(os.path.realpath(done.stdout.splitlines()[1]), os.path.realpath(self.dir))

  def test_still_kills_the_group_without_ps(self):
    (self.dir / "x").write_text("")
    with mock.patch.object(proc_tree, "descendants", return_value=[]):
      with self.assertRaises(subprocess.TimeoutExpired):
        proc_tree.run(f"sleep 60 & echo $! > {self.dir}/spin; wait", shell=True, timeout=1)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))

  def test_children_parses_ps_and_skips_noise(self):
    self.assertEqual(proc_tree._children("  2 1\n 3  2\nPID PPID\n\n4 2\n"), {1: [2], 2: [3, 4]})


if __name__ == "__main__":
  unittest.main()
