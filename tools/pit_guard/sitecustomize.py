# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Notes which test code reads the source file of the module under test.

py_pit puts this folder on PYTHONPATH for one run of the unchanged code, so Python loads this file
at the start of the test process and of every Python process that it starts. A test that reads the
source can tell mutants apart by their text, so its kills prove nothing about behaviour. Loading
the module, or reading it from code that is not a test (a tool that scans the repository), is fine.

Not seen: reads by programs other than Python, or by Python started with -I, -E or -S.
"""
import os
import sys

_HERE = os.path.dirname(os.path.realpath(__file__))
_STDLIB = os.path.dirname(os.path.realpath(os.__file__)) + os.sep
_LOADERS = ("runpy", "traceback", "warnings")  # they run the file, or show a line of it in a message


def _reader(frame, repo):
  """'file:line' of the test code behind this read, or '' if no test asked for the text."""
  while frame is not None:
    name = frame.f_code.co_filename
    if name == "<frozen importlib._bootstrap_external>" and frame.f_code.co_name == "get_code":
      return ""  # an import
    path = name if name.startswith("<") else os.path.realpath(name)
    if path.startswith((_STDLIB, "<frozen ")) or f"{os.sep}site-packages{os.sep}" in path:
      if frame.f_globals.get("__name__") in _LOADERS:
        return ""
      frame = frame.f_back
      continue
    rel = os.path.relpath(path, repo) if path.startswith(repo + os.sep) else path
    is_test = rel == path or rel.startswith("tests" + os.sep) or os.path.basename(rel).startswith("test")
    return f"{rel}:{frame.f_lineno}" if is_test else ""
  return ""


def _install(target, repo, log):
  base = os.path.basename(target)

  def hook(event, args):
    if event != "open" or not isinstance(args[0], (str, bytes, os.PathLike)):
      return
    path, mode, flags = args
    path = os.fsdecode(path)
    if os.path.basename(path) != base or os.path.realpath(path) != target:
      return
    if not ("r" in mode or "+" in mode if mode else flags & os.O_ACCMODE != os.O_WRONLY):
      return
    reader = _reader(sys._getframe().f_back, repo)  # no caller: Python opens the script to run
    if reader:
      fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
      try:
        os.write(fd, (reader + "\n").encode("utf-8", "replace"))
      finally:
        os.close(fd)

  sys.addaudithook(hook)


if os.environ.get("PY_PIT_GUARD_LOG"):
  _install(os.environ["PY_PIT_GUARD_TARGET"], os.environ["PY_PIT_GUARD_REPO"], os.environ["PY_PIT_GUARD_LOG"])

# Step aside, so that the tests see the usual sys.path and the computer's own sitecustomize still runs.
sys.path[:] = [p for p in sys.path if os.path.realpath(p) != _HERE]
_this = sys.modules.pop(__name__)
try:
  import sitecustomize  # noqa: E402,F401
except ModuleNotFoundError:
  sys.modules[__name__] = _this  # the import system needs an entry
