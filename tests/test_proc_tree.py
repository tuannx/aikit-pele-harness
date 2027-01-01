# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Tests for tools/proc_tree.py: a stopped run must leave no process behind."""
import contextlib
import io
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
    for path in (self.dir / "shell", self.dir / "spin"):
      if path.exists() and path.read_text().strip().isdigit():
        try:
          os.kill(int(path.read_text()), signal.SIGKILL)
        except ProcessLookupError:
          pass

  def _assert_all_gone(self):
    for name in ("shell", "spin"):
      self.assertFalse(alive(self._pid(name), wait_sec=5), f"{name} is still running")

  def test_timeout_kills_commands_in_other_sessions(self):
    self._time_out([sys.executable, "-c", RUNNER, str(self.dir)])
    self._assert_all_gone()

  def _time_out(self, cmd, **kwargs):
    """Runs `cmd` into its timeout, again with a longer one if a busy machine started it too slowly."""
    for timeout in (2, 20):
      with self.assertRaises(subprocess.TimeoutExpired):
        proc_tree.run(cmd, timeout=timeout, **kwargs)
      if (self.dir / "spin").exists():
        return

  def test_timeout_kills_a_background_process_whose_parent_exited(self):
    shell = f"(sleep 60 & echo $! > {self.dir}/spin); echo $$ > {self.dir}/shell; sleep 60"
    self._time_out([sys.executable, "-c", (
        "import subprocess, time\n"
        f"subprocess.Popen(['/bin/sh', '-c', {shell!r}], start_new_session=True)\n"
        "time.sleep(60)")])
    self._assert_all_gone()

  def test_failure_while_searching_leaves_nothing_stopped(self):
    with mock.patch.object(proc_tree, "_processes", side_effect=KeyboardInterrupt):
      with self.assertRaises(KeyboardInterrupt):
        proc_tree.run(f"echo $$ > {self.dir}/spin; sleep 60", shell=True, timeout=1)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))

  def test_sigterm_and_sighup_to_the_caller_kill_the_tree(self):
    script = (f"import sys; sys.path.insert(0, {os.path.join(ROOT, 'tools')!r}); import proc_tree\n"
              "proc_tree.exit_on_signals()\n"
              f"proc_tree.run([sys.executable, '-c', {RUNNER!r}, {str(self.dir)!r}], timeout=60)")
    both = (signal.SIGTERM, signal.SIGHUP)
    for sigs in ((signal.SIGTERM,), (signal.SIGHUP,), both, both, both):
      with self.subTest(sigs=sigs):
        caller = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
        self._pid("spin")
        self.addCleanup(caller.kill)
        for sig in sigs:
          os.killpg(caller.pid, sig)
        self.assertIn(caller.wait(timeout=20), [128 + sig for sig in sigs])
        self._assert_all_gone()
        for path in self.dir.glob("*"):
          path.unlink()

  def test_second_signal_during_the_search_still_kills_other_sessions(self):
    real = proc_tree._processes
    sent = []

    def interrupted():
      if not sent:
        sent.append(1)
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.05)
      return real()
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    self.addCleanup(signal.signal, signal.SIGINT, old)
    with mock.patch.object(proc_tree, "_processes", interrupted):
      with self.assertRaises(KeyboardInterrupt):
        proc_tree.run([sys.executable, "-c", RUNNER, str(self.dir)], timeout=4)
    self._assert_all_gone()

  def test_interrupt_after_the_leader_exited_kills_its_background_child(self):
    def interrupt():
      self._pid("spin")
      time.sleep(0.3)
      signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    self.addCleanup(signal.signal, signal.SIGINT, old)
    threading.Thread(target=interrupt, daemon=True).start()
    with self.assertRaises(KeyboardInterrupt):
      proc_tree.run(f"sleep 60 & echo $! > {self.dir}/spin", shell=True, timeout=30)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))

  def test_an_ignored_hangup_stays_ignored(self):
    old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    term = signal.getsignal(signal.SIGTERM)
    self.addCleanup(signal.signal, signal.SIGHUP, old)
    self.addCleanup(signal.signal, signal.SIGTERM, term)
    proc_tree.exit_on_signals()
    self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

  def test_does_not_walk_the_tree_of_a_pid_it_already_waited_for(self):
    with mock.patch.object(proc_tree, "kill_tree") as kill:
      with self.assertRaises(UnicodeDecodeError):
        proc_tree.run("printf '\\377'", shell=True, timeout=10)
    kill.assert_not_called()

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
    (self.dir / "runner.py").write_text(RUNNER, encoding="utf-8")
    for timeout in (2, 20):
      self.assertEqual(py_pit._run_test_cmd(self.dir, f"{sys.executable} runner.py .; true", timeout), "TIMEOUT")
      if (self.dir / "spin").exists():
        break
    self._assert_all_gone()

  def test_py_pit_stops_after_the_current_mutant_when_interrupted(self):
    repo = self.dir / "repo"
    repo.mkdir()
    (repo / "m.py").write_text("def f(a, b):\n  return a + b - a * b + a - b * a + b\n", encoding="utf-8")
    calls = []

    def fake(_cwd, _cmd, _timeout, _env=None):
      calls.append(1)
      if len(calls) == 3:  # the first mutant, after the two runs of unchanged code
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
      time.sleep(0 if len(calls) < 3 else 0.3)
      return "SURVIVED"
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    self.addCleanup(signal.signal, signal.SIGINT, old)
    with mock.patch.object(py_pit, "_run_test_cmd", fake), self.assertRaises(KeyboardInterrupt):
      py_pit.run_mutation_suite(repo, "m.py", "true", jobs=1)
    self.assertIn(len(calls), (3, 4))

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
    warning = io.StringIO()
    with mock.patch.object(proc_tree, "_processes", side_effect=OSError("no ps")), \
        contextlib.redirect_stderr(warning):
      with self.assertRaises(subprocess.TimeoutExpired):
        proc_tree.run(f"sleep 60 & echo $! > {self.dir}/spin; wait", shell=True, timeout=1)
    self.assertFalse(alive(self._pid("spin"), wait_sec=5))
    self.assertIn("may keep running", warning.getvalue())

  def test_parses_ps_and_proc(self):
    self.assertEqual(proc_tree._parse_ps("  2 1 2\n 3  2 2\nPID PPID PGID\n\n4 2\n"), [(2, 1, 2), (3, 2, 2)])
    self.assertEqual(proc_tree._parse_stat("7 (a) b) S 3 5 5 0 -1"), (7, 3, 5))
    self.assertIn(os.getpid(), [row[0] for row in proc_tree._processes()])

  def test_members_follow_parents_and_groups_but_not_the_callers_group(self):
    rows = [(10, 1, 10), (20, 10, 20), (30, 20, 30), (31, 1, 30), (32, 31, 32), (40, 10, 10), (50, 1, 50)]
    self.assertEqual(proc_tree._members(20, rows), {20, 30, 31, 32})


if __name__ == "__main__":
  unittest.main()
