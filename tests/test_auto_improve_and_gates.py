# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline unit tests for pre_push_gate, hooks_guard, and auto_improve workflow."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import auto_improve  # noqa: E402
import colab_batch  # noqa: E402
import pre_push_gate  # noqa: E402
import run_local  # noqa: E402


class WorkflowAndGateTests(unittest.TestCase):

  def test_pre_push_gate_self_test_and_tiers(self):
    self.assertEqual(pre_push_gate.run_self_test(), 0)
    self.assertEqual(pre_push_gate.classify_tier(["serve.py", "docs/x.md"])[0], 3)
    self.assertEqual(pre_push_gate.classify_tier(["alien/pele_eng_kernel.aln"])[0], 2)
    # Several Tier2 paths must still cap at Tier-2 (never escalate past 2).
    self.assertEqual(pre_push_gate.classify_tier(["a.py", "b.py", "c.py"])[0], 2)
    self.assertEqual(pre_push_gate.classify_tier([".alien-harness/skills/x/SKILL.md"])[0], 1)

  def test_pre_push_gate_prefix_tier3_git_capture_and_changed_files_modes(self):
    # Prefix-only Tier3 match (kills boolop Or->And on the TIER3 any() check).
    self.assertEqual(pre_push_gate.classify_tier([".github/workflows/ci.yml"])[0], 3)
    self.assertEqual(pre_push_gate.classify_tier(["tools/pre_push_gate.py"])[0], 3)

    class _FakeRes:
      def __init__(self, returncode, stdout):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stdout if stdout is not None else ""

    # _git must call subprocess.run with capture_output=True and text=True
    # (kills bool_const True->False on either kwarg); stubbed so no real git is needed.
    class _StubSubprocess:
      @staticmethod
      def run(cmd, **kw):
        ok = bool(kw.get("capture_output")) and bool(kw.get("text"))
        return _FakeRes(0, "out" if ok else None)

    real_subprocess = pre_push_gate.subprocess
    pre_push_gate.subprocess = _StubSubprocess
    try:
      ver = pre_push_gate._git("--version")
    finally:
      pre_push_gate.subprocess = real_subprocess
    self.assertIsInstance(ver.stdout, str)
    self.assertIsInstance(ver.stderr, str)

    # Fake _git pins _changed_files mode dispatch and returncode handling deterministically.
    calls = []

    def fake_git(*args):
      calls.append(args)
      joined = " ".join(args)
      if "--cached" in args:
        return _FakeRes(0, "cached.txt\n")
      if "ls-files" in args:
        return _FakeRes(0, "tracked.txt\n\n sp ace.txt \n")
      if "..." in joined:
        return _FakeRes(0, "ranged.txt\n")
      return _FakeRes(0, "")

    real_git = pre_push_gate._git
    pre_push_gate._git = fake_git
    try:
      # mode="staged" must use `diff --cached` (kills Eq->NotEq on mode == "staged").
      self.assertEqual(pre_push_gate._changed_files("staged", "main"), ["cached.txt"])
      # mode="range" must use `diff <base>...HEAD` (kills Eq->NotEq on mode == "range").
      self.assertEqual(pre_push_gate._changed_files("range", "main"), ["ranged.txt"])
      # mode="all" must use `ls-files` and ignore base_ref entirely, stripping blank lines.
      self.assertEqual(
          pre_push_gate._changed_files("all", "no-such-ref"), ["tracked.txt", "sp ace.txt"],
      )
      self.assertTrue(any("ls-files" in c for c in calls))
      # Non-zero git returncode yields [] (kills NotEq->Eq and 0->1 on res.returncode != 0).
      pre_push_gate._git = lambda *a: _FakeRes(1, "should_be_ignored.txt\n")
      self.assertEqual(pre_push_gate._changed_files("all", "main"), [])
      self.assertEqual(pre_push_gate._changed_files("staged", "main"), [])
    finally:
      pre_push_gate._git = real_git

  def test_dir_density_and_secret_scan_edge_cases(self):
    """Kills surviving mutants in check_dir_density and check_secrets_and_forbidden."""

    class _FakeRes:
      def __init__(self, returncode, stdout):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""

    real_git = pre_push_gate._git
    try:
      cap = pre_push_gate.MAX_DIR_FILES
      ok_dir = [f"dense/f{i}.txt" for i in range(cap)]
      over_dir = [f"over/f{i}.txt" for i in range(cap + 1)]
      root_files = [f"f{i}.txt" for i in range(cap + 1)]
      pre_push_gate._git = lambda *a: _FakeRes(0, "\n".join(ok_dir + over_dir + root_files) + "\n")
      viol = pre_push_gate.check_dir_density()
      joined = "\n".join(viol)
      # Exactly MAX_DIR_FILES is allowed (kills Gt->GtE on cnt > MAX_DIR_FILES).
      self.assertFalse(any("dense" in v for v in viol), joined)
      self.assertTrue(any("'over'" in v for v in viol), joined)
      # Root-level files (empty dirname) bucket under "." (kills boolop Or->And on dirname or ".").
      self.assertTrue(any(v.startswith("dir-density: '.'") for v in viol), joined)
      # Non-zero git status yields no violations (kills NotEq->Eq and int_const 0->1).
      pre_push_gate._git = lambda *a: _FakeRes(1, "\n".join(over_dir) + "\n")
      self.assertEqual(pre_push_gate.check_dir_density(), [])
    finally:
      pre_push_gate._git = real_git

    # Token assembled at runtime so this tracked file stays free of the literal pattern.
    tok = "AI" + "za" + "Q" * 24
    with tempfile.TemporaryDirectory() as tmp:
      tmp_root = Path(tmp)
      (tmp_root / "tools").mkdir()
      (tmp_root / "tools" / "pre_push_gate.py").write_text(tok, encoding="utf-8")
      (tmp_root / "clean.py").write_text("x = 1\n", encoding="utf-8")
      real_root = pre_push_gate.ROOT
      pre_push_gate.ROOT = tmp_root
      try:
        # Skip-listed gate tools are never scanned (kills compare In->NotIn on the skip tuple).
        self.assertEqual(pre_push_gate.check_secrets_and_forbidden(["tools/pre_push_gate.py"]), [])
        # ROOT / rel path join (kills binop Div->Mult) with a clean existing file.
        self.assertEqual(pre_push_gate.check_secrets_and_forbidden(["clean.py"]), [])
        # A missing path must short-circuit on is_file() before stat() (kills boolop And->Or).
        self.assertEqual(pre_push_gate.check_secrets_and_forbidden(["missing.py"]), [])
        # Positive control: an actual token in a scanned file is still reported.
        (tmp_root / "leak.py").write_text("k = " + tok + "\n", encoding="utf-8")
        self.assertTrue(pre_push_gate.check_secrets_and_forbidden(["leak.py"]))
      finally:
        pre_push_gate.ROOT = real_root

  def test_gate_boundaries_taskbridge_identity_and_codegraph_path(self):
    """Kills surviving mutants in check_secrets_and_forbidden (size boundary),
    check_taskbridge_unchanged (git returncode / is_file / byte equality),
    and check_alien_harness_codegraph (which() or fallback resolution)."""
    tok = "AI" + "za" + "Q" * 24

    class _FakeRes:
      def __init__(self, returncode, stdout):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""

    # ---- check_secrets_and_forbidden: exact 2_000_000-byte scan boundary (kills LtE->Lt) ----
    limit = 2_000_000
    with tempfile.TemporaryDirectory() as tmp:
      tmp_root = Path(tmp)
      head = "k = " + tok + "\n"
      (tmp_root / "edge.txt").write_text(head + "x" * (limit - len(head)), encoding="utf-8")
      self.assertEqual((tmp_root / "edge.txt").stat().st_size, limit)
      real_root = pre_push_gate.ROOT
      pre_push_gate.ROOT = tmp_root
      try:
        # A file exactly at the cap is still scanned (mutant `<` would skip it silently).
        self.assertTrue(pre_push_gate.check_secrets_and_forbidden(["edge.txt"]))
      finally:
        pre_push_gate.ROOT = real_root

    # ---- check_taskbridge_unchanged: returncode, is_file, byte-identity matrix ----
    real_git = pre_push_gate._git
    real_root = pre_push_gate.ROOT
    with tempfile.TemporaryDirectory() as tmp:
      tmp_root = Path(tmp)
      pre_push_gate.ROOT = tmp_root
      try:
        pre_push_gate._git = lambda *a: _FakeRes(0, "upstream-bytes\n")
        # Missing sponsor file is reported (kills negate_drop on `not cur_path.is_file()`).
        self.assertEqual(
            pre_push_gate.check_taskbridge_unchanged("main"), ["taskbridge.py missing"],
        )
        # Byte-identical copy passes (kills binop Div->Mult on ROOT / "taskbridge.py"
        # and compare NotEq->Eq on read_text() != base.stdout).
        tb = tmp_root / "taskbridge.py"
        tb.write_text("upstream-bytes\n", encoding="utf-8")
        self.assertEqual(pre_push_gate.check_taskbridge_unchanged("main"), [])
        # One differing byte is a violation; a successful `git show` (rc=0) must NOT
        # short-circuit to [] (kills NotEq->Eq and int_const 0->1 on returncode != 0).
        tb.write_text("upstream-bytez\n", encoding="utf-8")
        viol = pre_push_gate.check_taskbridge_unchanged("main")
        self.assertEqual(len(viol), 1, viol)
        self.assertIn("taskbridge.py modified", viol[0])
        # Unknown base ref (git show fails) is skipped rather than flagged.
        pre_push_gate._git = lambda *a: _FakeRes(128, "")
        self.assertEqual(pre_push_gate.check_taskbridge_unchanged("no-such-ref"), [])
      finally:
        pre_push_gate._git = real_git
        pre_push_gate.ROOT = real_root

    # ---- check_alien_harness_codegraph: `shutil.which(...) or fallback` resolution ----
    with tempfile.TemporaryDirectory() as tmp:
      tmp_root = Path(tmp)
      fake_ah = tmp_root / "alien-harness"
      fake_ah.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
      fake_ah.chmod(0o755)
      plain_ah = tmp_root / "not-executable"
      plain_ah.write_text("x", encoding="utf-8")
      plain_ah.chmod(0o644)
      mk = lambda out: subprocess.CompletedProcess([], 0, out, "")  # noqa: E731
      seen = []

      reply = [mk("")]

      def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        return reply[0]

      with mock.patch.object(pre_push_gate.Path, "home", staticmethod(lambda: tmp_root / "nohome")):
        # PATH hit must be preferred over the ~/.local/bin fallback (kills boolop Or->And).
        with mock.patch.object(pre_push_gate.shutil, "which", lambda name: str(fake_ah)):
          reply[0] = mk("codegraph audit: files=11 edges=13 cycles=1 smells=1\n")
          with mock.patch.object(pre_push_gate.subprocess, "run", fake_run):
            ok, msg = pre_push_gate.check_alien_harness_codegraph()
        self.assertTrue(ok, msg)
        self.assertIn("codegraph OK", msg)
        self.assertIn("cycles=1", msg)
        # At the baseline ceiling (cycles=1, smells=1) the audit must still pass
        # (kills Gt->GtE on both threshold comparisons).
        self.assertIn("smells=1", msg)
        # Subprocess must be invoked with capture_output/text (kills bool_const True->False).
        cmd0, kw0 = seen[-1]
        self.assertEqual(cmd0[0], str(fake_ah))
        self.assertIn("/graph audit", kw0.get("input", ""))
        self.assertTrue(kw0.get("capture_output"))
        self.assertTrue(kw0.get("text"))

        # No binary anywhere => deterministic skip (kills isfile(None) crash from Or->And).
        with mock.patch.object(pre_push_gate.shutil, "which", lambda name: None):
          ok_skip, msg_skip = pre_push_gate.check_alien_harness_codegraph()
        self.assertTrue(ok_skip, msg_skip)
        self.assertIn("not found", msg_skip)

        # Present but non-executable binary is also a skip (kills boolop Or->And on
        # `not isfile(ah) or not os.access(ah, os.X_OK)`).
        with mock.patch.object(pre_push_gate.shutil, "which", lambda name: str(plain_ah)):
          ok_noexec, msg_noexec = pre_push_gate.check_alien_harness_codegraph()
        self.assertTrue(ok_noexec, msg_noexec)
        self.assertIn("not found", msg_noexec)

        # A new cycle/smell beyond the single upstream baseline fails the gate
        # (kills int_const 1->0 on both thresholds).
        with mock.patch.object(pre_push_gate.shutil, "which", lambda name: str(fake_ah)):
          for bad_out, tag in (
              ("codegraph audit: files=11 edges=14 cycles=2 smells=0\n", "cycles=2"),
              ("codegraph audit: files=11 edges=14 cycles=0 smells=2\n", "smells=2"),
          ):
            reply[0] = mk(bad_out)
            with mock.patch.object(pre_push_gate.subprocess, "run", fake_run):
              ok_bad, msg_bad = pre_push_gate.check_alien_harness_codegraph()
            self.assertFalse(ok_bad, msg_bad)
            self.assertIn("codegraph regression", msg_bad)
            self.assertIn(tag, msg_bad)

          # Unparseable audit output fails closed (kills bool_const False->True).
          reply[0] = mk("no summary here\n")
          with mock.patch.object(pre_push_gate.subprocess, "run", fake_run):
            ok_unparsed, msg_unparsed = pre_push_gate.check_alien_harness_codegraph()
        self.assertFalse(ok_unparsed, msg_unparsed)
        self.assertIn("failed to produce summary", msg_unparsed)

  def test_main_wiring_full_mode_venv_paths_and_touched_py_hygiene(self):
    """Kills surviving mutants inside main(): the touched-`.py` AST hygiene loop
    (line 195 boolop And->Or, compare NotEq->Eq, binop Div->Mult; line 196 Div->Mult)
    and the .venv interpreter / ruff path joins (line 199/200 binop Div->Mult)."""
    seen = []

    class _FakeRun:
      @staticmethod
      def run(cmd, **kw):
        seen.append((list(cmd), kw))
        # capture_output/text are required for every --full subprocess (kills
        # bool_const True->False on either kwarg, ruff probe included).
        ok = bool(kw.get("capture_output")) and bool(kw.get("text"))
        return subprocess.CompletedProcess(cmd, 0 if ok else 1, "", "")

    with tempfile.TemporaryDirectory() as tmp:
      tmp_root = Path(tmp)
      venv_bin = tmp_root / ".venv" / "bin"
      venv_bin.mkdir(parents=True)
      fake_py = venv_bin / "python"
      fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
      fake_ruff = venv_bin / "ruff"
      fake_ruff.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
      bare_except = "try:\n  pass\nexcept:\n  pass\n"
      (tmp_root / "clean.py").write_text("x = 1\n", encoding="utf-8")
      (tmp_root / "dirty.py").write_text(bare_except, encoding="utf-8")
      # Same bare-except body, but a non-.py path: must never be AST-scanned.
      (tmp_root / "notes.txt").write_text(bare_except, encoding="utf-8")
      # taskbridge.py is exempt from the hygiene loop even with a bare except.
      (tmp_root / "taskbridge.py").write_text(bare_except, encoding="utf-8")

      paths = ["clean.py"]

      with mock.patch.object(pre_push_gate, "ROOT", tmp_root), \
          mock.patch.object(pre_push_gate, "_changed_files", lambda mode, base: list(paths)), \
          mock.patch.object(pre_push_gate, "check_dir_density", lambda: []), \
          mock.patch.object(pre_push_gate, "check_taskbridge_unchanged", lambda base: []), \
          mock.patch.object(
              pre_push_gate, "check_alien_harness_codegraph",
              lambda: (True, "codegraph OK (stub)"),
          ), \
          mock.patch.object(pre_push_gate.subprocess, "run", _FakeRun.run):

        def run_main(selected):
          paths[:] = selected
          seen.clear()
          out, err = io.StringIO(), io.StringIO()
          with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = pre_push_gate.main(["--full", "--base", "main"])
          return rc, out.getvalue(), err.getvalue()

        # Clean touched .py file passes and drives every --full subprocess through
        # the .venv interpreter/ruff paths (kills Div->Mult on lines 195/196/199/200).
        rc, out, err = run_main(["clean.py"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("ruff check: PASS", out)
        self.assertIn("notebook check: PASS", out)
        self.assertIn("unittest: PASS", out)
        cmds = [c for c, _ in seen]
        self.assertIn([str(fake_ruff), "check", "."], cmds, cmds)
        nb = [c for c in cmds if c and c[-1] == "tools/check_notebook.py"]
        self.assertEqual(len(nb), 1, cmds)
        self.assertEqual(nb[0][0], str(fake_py))
        ut = [c for c in cmds if "unittest" in c]
        self.assertEqual(len(ut), 1, cmds)
        self.assertEqual(ut[0][0], str(fake_py))
        self.assertIn("discover", ut[0])

        # A non-.py path is never AST-scanned even when the file exists and has a
        # bare except (kills boolop And->Or on the line-195 guard).
        rc, out, err = run_main(["notes.txt"])
        self.assertEqual(rc, 0, err)

        # A touched .py file with a bare except is reported (kills compare NotEq->Eq,
        # whose mutant would skip scanning every non-taskbridge .py file).
        rc, out, err = run_main(["dirty.py"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("dirty.py", err)
        self.assertIn("bare 'except:'", err)

        # taskbridge.py stays exempt from the hygiene loop (kills the opposite
        # direction of compare NotEq->Eq on the same guard).
        rc, out, err = run_main(["taskbridge.py"])
        self.assertEqual(rc, 0, err)

  def test_hooks_guard_blocks_taskbridge_and_secrets_and_allows_normal(self):
    script = os.path.join(ROOT, "tools", "hooks_guard.py")
    # Block taskbridge.py edit
    p1 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "edit_file", "tool_input": {"path": "taskbridge.py"}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p1.returncode, 2)
    # Block secret literal
    fake_tok = "ghp_" + "A" * 24
    p2 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "write_file", "tool_input": {"path": "a.py", "content": fake_tok}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p2.returncode, 2)
    # Allow clean edit
    p3 = subprocess.run(
        [sys.executable, script, "--pre"],
        input=json.dumps({"tool_name": "edit_file", "tool_input": {"path": "verify.py", "new_text": "ok"}}),
        capture_output=True, text=True, timeout=10,
    )
    self.assertEqual(p3.returncode, 0)

  @staticmethod
  def _run_hooks_guard(mode, payload):
    script = os.path.join(ROOT, "tools", "hooks_guard.py")
    return subprocess.run(
        [sys.executable, script, mode],
        input=json.dumps(payload), capture_output=True, text=True, timeout=10,
    )

  def test_hooks_guard_pre_gate_matrix(self):
    # Non-write tools must never be path-gated (kills boolop And->Or on
    # `tool_name in (...) and path`: the mutant would deny read-only calls).
    r = self._run_hooks_guard("--pre", {"tool_name": "read", "tool_input": {"path": "taskbridge.py"}})
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    r = self._run_hooks_guard("--pre", {"tool": "read", "arguments": {"path": "artifacts/x.json"}})
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ".env" keeps its leading dot after "./"-only normalization and is blocked.
    r = self._run_hooks_guard("--pre", {"tool_name": "write", "tool_input": {"path": "./.env"}})
    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    # Verifier taint branch is reachable: a dotfile path must keep its dot.
    rec = ".arcade-attest/decision-record.json"
    # content-only (no new_text) is denied -> kills boolop Or->And on the
    # `args.get("content") or args.get("new_text")` extraction.
    r = self._run_hooks_guard("--pre", {"tool_name": "write", "tool_input": {"path": rec, "content": "{}"}})
    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
    # new_text-only is denied too (same Or->And, other operand).
    r = self._run_hooks_guard("--pre", {"tool_name": "edit", "tool_input": {"path": rec, "new_text": "{}"}})
    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
    # Weakening token present -> allowed (kills compare NotIn->In and
    # boolop And->Or on `"no_new_smells" not in content and content`).
    r = self._run_hooks_guard(
        "--pre",
        {"tool_name": "write", "tool_input": {"path": rec, "content": '{"no_new_smells": true}'}},
    )
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    # Empty content is not a weakening -> allowed (kills boolop And->Or).
    r = self._run_hooks_guard("--pre", {"tool_name": "write", "tool_input": {"path": rec, "content": ""}})
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # bash-only command gates: git push to main and kaggle submit are denied
    # (kills boolop Or->And on `args.get("command") or ""`, which would blank
    # every command and disable both denials).
    r = self._run_hooks_guard("--pre", {"tool_name": "bash", "tool_input": {"command": "git push origin main"}})
    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
    r = self._run_hooks_guard("--pre", {"tool_name": "bash", "tool_input": {"command": "kaggle competitions submit -f x"}})
    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
    # A non-bash tool carrying the same string is not command-gated
    # (kills compare Eq->NotEq on `if tool_name == "bash":`).
    r = self._run_hooks_guard(
        "--pre", {"tool_name": "read", "tool_input": {"command": "git push origin main"}},
    )
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    # Benign bash is allowed.
    r = self._run_hooks_guard("--pre", {"tool_name": "bash", "tool_input": {"command": "ls -la"}})
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

  def test_hooks_guard_post_syntax_gate(self):
    with tempfile.TemporaryDirectory() as tmp:
      bad = os.path.join(tmp, "bad.py")
      good = os.path.join(tmp, "good.py")
      Path(bad).write_text("def f(:\n", encoding="utf-8")
      Path(good).write_text("def f():\n  return 1\n", encoding="utf-8")

      # tool_name + tool_input only: both the `tool_name or tool` and the
      # `tool_input or arguments` extractions must work (kills boolop Or->And
      # on lines 75 and 76, whose mutants would blank the tool/args and allow).
      r = self._run_hooks_guard("--post", {"tool_name": "write", "tool_input": {"path": bad}})
      self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

      # Alternate alias keys with a JSON-string arguments blob.
      r = self._run_hooks_guard("--post", {"tool": "edit", "arguments": json.dumps({"path": bad})})
      self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

      # file_path alias.
      r = self._run_hooks_guard("--post", {"tool_name": "edit_file", "tool_input": {"file_path": bad}})
      self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

      # Valid Python and non-.py paths pass.
      r = self._run_hooks_guard("--post", {"tool_name": "write", "tool_input": {"path": good}})
      self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
      r = self._run_hooks_guard("--post", {"tool_name": "read", "tool_input": {"path": bad}})
      self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
      r = self._run_hooks_guard("--post", {"tool_name": "bash", "tool_input": {"command": "true"}})
      self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

  def test_verifier_taint_and_kill_switch(self):
    taints = auto_improve.check_verifier_taint(
        ["taskbridge.py", ".arcade-attest/decision-record.json"],
        "+@unittest.skip('flaky')\n+PIT_MIN_SCORE ?= 7000\n",
    )
    self.assertGreaterEqual(len(taints), 4)
    self.assertEqual(auto_improve.check_verifier_taint(["verify.py"], "+x = 1\n"), [])

    prev = os.environ.get("PELE_IMPROVE_KILL")
    try:
      os.environ["PELE_IMPROVE_KILL"] = "1"
      active, why = auto_improve.kill_switch_active()
      self.assertTrue(active)
      self.assertIn("PELE_IMPROVE_KILL", why)
    finally:
      if prev is None:
        os.environ.pop("PELE_IMPROVE_KILL", None)
      else:
        os.environ["PELE_IMPROVE_KILL"] = prev

  def test_kill_switch_table_all_branches(self):
    """Table-driven: env var, explicit PELE_IMPROVE_KILL_FILE, HOME default file, and the no-kill path."""
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("PELE_IMPROVE_KILL")}
    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      home = tmp_path / "home"
      home.mkdir()
      explicit = tmp_path / "explicit-kill"
      cases = [
          ("env=1", {"PELE_IMPROVE_KILL": "1"}, [], True),
          ("env=true", {"PELE_IMPROVE_KILL": "true"}, [], True),
          ("env=YES padded", {"PELE_IMPROVE_KILL": " YES "}, [], True),
          ("env=0 is not a kill", {"PELE_IMPROVE_KILL": "0"}, [], False),
          ("HOME kill file", {}, [home / ".pele-improve-kill"], True),
          ("explicit kill file", {"PELE_IMPROVE_KILL_FILE": str(explicit)}, [explicit], True),
          ("explicit file missing", {"PELE_IMPROVE_KILL_FILE": str(explicit)}, [], False),
          ("empty env falls back to HOME", {"PELE_IMPROVE_KILL_FILE": ""}, [], False),
          ("no kill switch at all", {}, [], False),
      ]
      for name, env, files, expected in cases:
        with self.subTest(case=name):
          for leftover in (home / ".pele-improve-kill", explicit):
            leftover.unlink(missing_ok=True)
          for f in files:
            f.write_text("kill\n")
          with mock.patch.dict(os.environ, {**base_env, **env}, clear=True), mock.patch.object(auto_improve, "HOME", home):
            active, why = auto_improve.kill_switch_active()
          self.assertEqual(active, expected, (name, why))
          self.assertEqual(bool(why), expected, (name, why))

  def test_collect_changes_snapshots_worktree_without_git_env_leak(self):
    """collect_changes succeeds on a dirty tree and ignores GIT_* inherited from the caller's environment."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PELE_IMPROVE_KILL"))}
    env = {
        **clean, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
    }

    def run(cwd, *args):
      return subprocess.run(["git", "-C", str(cwd), *args], env=env, capture_output=True, text=True, check=True).stdout.strip()

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "repo"
      repo.mkdir()
      run(repo, "init", "-q", "-b", "main")
      (repo / "a.txt").write_text("1\n")
      run(repo, "add", "-A")
      run(repo, "commit", "-qm", "base")
      base = run(repo, "rev-parse", "HEAD")
      (repo / "a.txt").write_text("1\n2\n")
      (repo / "new.txt").write_text("new\n")
      # A caller-provided GIT_OBJECT_DIRECTORY (an empty store) would hide every object if GIT_* were not filtered.
      empty_store = Path(tmp) / "empty-objects"
      empty_store.mkdir()
      poisoned = {**clean, "GIT_OBJECT_DIRECTORY": str(empty_store)}
      with mock.patch.dict(os.environ, poisoned, clear=True):
        paths, patch, tree = auto_improve.collect_changes(repo, repo, base)
      self.assertEqual(sorted(paths), ["a.txt", "new.txt"])
      self.assertIn("+2", patch)
      self.assertIn("new.txt", patch)
      self.assertTrue(tree)
      link = Path(tmp) / "linked-wt"
      link.symlink_to(repo, target_is_directory=True)
      with self.assertRaisesRegex(RuntimeError, "link"):
        auto_improve.collect_changes(repo, link, base)

  def test_synthetic_public_benchmark_scores_perfect_offline(self):
    res = auto_improve.run_synthetic_public_benchmark()
    self.assertTrue(res["all_perfect"], res)
    self.assertEqual(res["mean_score"], 1.0)
    self.assertEqual(set(res["tasks"].keys()), {"beam-mini", "footing-mini", "diaphragm-mini"})

  def test_synthetic_public_benchmark_preexisting_output_dir_and_bearing_boundary(self):
    """Kills makedirs exist_ok=True->False (all 3 tasks) and bearing_ok LtE->Lt (exact equality)."""
    real_td = tempfile.TemporaryDirectory

    @contextlib.contextmanager
    def _preexisting_output_dir(prefix=None, dir=None):
      with real_td(prefix=prefix) as td:
        os.makedirs(os.path.join(td, "output"), exist_ok=True)
        yield td

    with mock.patch.object(auto_improve.tempfile, "TemporaryDirectory",
                           side_effect=_preexisting_output_dir):
      res = auto_improve.run_synthetic_public_benchmark()
    self.assertTrue(res["all_perfect"], res)
    self.assertEqual(res["mean_score"], 1.0)

    # footing boundary: q_applied == q_allowable exactly -> bearing_ok must be True (<= not <).
    grader_src = (
        "import json, os\n"
        "def grade(workdir):\n"
        "  p = json.load(open(os.path.join(workdir, 'output', 'results.json')))\n"
        "  ok = p['bearing_ok'] is True and p['q_applied_kPa'] == 100.0\n"
        "  return {'score': 1.0 if ok else 0.0, 'bearing_ok': p['bearing_ok']}\n"
    )
    with tempfile.TemporaryDirectory() as td:
      root = Path(td)
      (root / "tasks").mkdir()
      for name in ("beam-mini", "diaphragm-mini"):
        (root / "tasks" / name).symlink_to(auto_improve.ROOT / "tasks" / name)
      foot = root / "tasks" / "footing-mini"
      (foot / "data").mkdir(parents=True)
      (foot / "data" / "footing.json").write_text(json.dumps({
          "width_B_m": 2.0, "length_L_m": 2.0, "depth_m": 1.0, "column_load_kN": 400.0,
          "soil": {"cohesion_kPa": 10.0, "friction_angle_deg": 30.0, "unit_weight_kN_m3": 18.0,
                   "poisson_ratio": 0.3, "influence_factor_Is": 0.88, "elastic_modulus_Es_kPa": 28000.0},
          "clay_layer": {"thickness_m": 2.0, "e0": 0.9, "Cc": 0.25,
                         "sigma0_kPa": 90.0, "dsigma_kPa": 35.0},
          "required_fs_bearing": 3.0, "allowable_settlement_mm": 50.0,
      }), encoding="utf-8")
      (foot / "grader.py").write_text(grader_src, encoding="utf-8")
      bearing = {"q_ultimate_kPa": 300.0, "q_allowable_kPa": 100.0}
      settlement = {"elastic_settlement_mm": 1.0, "consolidation_settlement_mm": 2.0,
                    "total_settlement_mm": 3.0, "settlement_ok": True}
      with mock.patch.object(auto_improve, "ROOT", root), \
          mock.patch.object(auto_improve.pele_calc_mcp, "eng_geotech_bearing", return_value=bearing), \
          mock.patch.object(auto_improve.pele_calc_mcp, "eng_footing_settlement", return_value=settlement):
        res = auto_improve.run_synthetic_public_benchmark()
      self.assertEqual(res["tasks"]["footing-mini"]["score"], 1.0, res["tasks"]["footing-mini"])
      self.assertEqual(res["tasks"]["footing-mini"]["bearing_ok"], True)
      self.assertTrue(res["all_perfect"], res)

  def test_run_alien_pit_gate_resolves_alien_dir_env_and_default(self):
    """Kills Or->And on ALIEN_DIR env lookup: env dir wins; unset falls back to DEFAULT_ALIEN_DIR."""
    def _make_alien(base):
      (base / "build").mkdir(parents=True)
      (base / "build" / "alien").write_text("#!/bin/sh\n", encoding="utf-8")
      return base

    with tempfile.TemporaryDirectory() as td:
      tmp = Path(td)
      env_alien = _make_alien(tmp / "env-alien")
      default_alien = _make_alien(tmp / "default-alien")
      pit_bin = tmp / "alien-pit"
      pit_bin.write_text("#!/bin/sh\n", encoding="utf-8")
      fake_root = tmp / "root"
      (fake_root / "build").mkdir(parents=True)
      base_env = {k: v for k, v in os.environ.items() if k != "ALIEN_DIR"}
      rows = [
          ("env", {**base_env, "ALIEN_DIR": str(env_alien)}, env_alien),
          ("default", base_env, default_alien),
      ]
      for name, env, expected_dir in rows:
        def fake_run(cmd, **kw):
          (fake_root / "build" / "pit_pele_eng_report.json").write_text(
              json.dumps({"summary": {"score_bps": 10000}}), encoding="utf-8")
          return types.SimpleNamespace(returncode=0, stdout="")

        with self.subTest(alien_dir=name), \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(auto_improve, "DEFAULT_ALIEN_DIR", default_alien), \
            mock.patch.object(auto_improve, "ROOT", fake_root), \
            mock.patch.object(auto_improve, "_alien_pit_bin", return_value=str(pit_bin)), \
            mock.patch.object(auto_improve.proc_tree, "run", side_effect=fake_run) as run_mock:
          res = auto_improve.run_alien_pit_gate(min_score=9500)
        cmd = run_mock.call_args[0][0]
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["summary"], {"score_bps": 10000})
        self.assertIn("9500", cmd)
        self.assertTrue(any(str(expected_dir / "lib") in part for part in cmd), (name, cmd))
        other = default_alien if name == "env" else env_alien
        self.assertFalse(any(str(other / "lib") in part for part in cmd), (name, cmd))

  def test_deepseek_defaults_wire_format_pricing_and_live_cmd(self):
    # Provider auto-detection chooses DeepSeek when DEEPSEEK_API_KEY is set
    key, model, url, interval = run_local.resolve_provider_defaults(
        "auto", None, None, None, env={"DEEPSEEK_API_KEY": "ds-test"},
    )
    self.assertEqual((key, model, url, interval), ("ds-test", "deepseek-chat", "https://api.deepseek.com/v1", "0.2"))

    # A deepseek model NAME selects DeepSeek even when the provider preset says
    # otherwise (kills Cmp In->NotIn on run_local.py `"deepseek" in model.lower()`).
    key_n, model_n, url_n, interval_n = run_local.resolve_provider_defaults(
        "gemini", "DeepSeek-R1", None, None,
        env={"DEEPSEEK_API_KEY": "ds-name", "GEMINI_API_KEY": "gm-name"},
    )
    self.assertEqual(
        (key_n, model_n, url_n, interval_n),
        ("ds-name", "DeepSeek-R1", run_local.DEEPSEEK_OPENAI, "0.2"))

    # Preserves Gemini default when GEMINI_API_KEY is set
    key_g, model_g, url_g, interval_g = run_local.resolve_provider_defaults(
        "auto", None, None, None, env={"GEMINI_API_KEY": "gm-test"},
    )
    self.assertEqual((key_g, model_g, url_g, interval_g), ("gm-test", "gemini-helium", run_local.GEMINI_OPENAI, "4.5"))

    # Pricing proxy for deepseek-chat (0.28/M in, 0.028/M cached, 0.42/M out)
    cost = colab_batch.cost_proxy({"input": 1_000_000, "cached": 500_000, "output": 1_000_000}, model="deepseek-chat")
    self.assertAlmostEqual(cost, 0.14 + 0.014 + 0.42, places=6)

    # alien-harness live command wires DeepSeek + pele-calc MCP
    cmd = auto_improve.build_alien_harness_live_cmd(
        "/usr/local/bin/alien-harness", Path(ROOT), "/tmp/db",
        "deepseek", "deepseek-chat", "openai", "", "DEEPSEEK_API_KEY",
    )
    self.assertIn("--provider", cmd)
    self.assertEqual(cmd[cmd.index("--provider") + 1], "deepseek")
    self.assertEqual(cmd[cmd.index("--model") + 1], "deepseek-chat")
    self.assertEqual(cmd[cmd.index("--api-key-env") + 1], "DEEPSEEK_API_KEY")
    self.assertTrue(any("pele-calc=" in c for c in cmd))

    # Mock OpenAI-compatible DeepSeek endpoint verifies max_completion_tokens=8192,
    # omitted reasoning_effort, and prompt_cache_hit_tokens accounting.
    captured = []

    class DeepSeekMock(BaseHTTPRequestHandler):
      def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        captured.append(body)
        out = {
            "id": "ds_1", "object": "chat.completion", "created": 0, "model": body.get("model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 20, "total_tokens": 520, "prompt_cache_hit_tokens": 400},
        }
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

      def log_message(self, *a):
        pass

    srv = HTTPServer(("127.0.0.1", 0), DeepSeekMock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
      with tempfile.TemporaryDirectory() as d:
        env = {k: v for k, v in os.environ.items() if k not in ("MODEL_NAME", "GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL")}
        env["DEEPSEEK_API_KEY"] = "ds-mock-key"
        p = subprocess.run(
            [
                sys.executable, os.path.join(ROOT, "run_local.py"),
                "--provider", "deepseek", "--no-verify",
                "--task", os.path.join(ROOT, "tasks", "beam-mini"),
                "--base-url", f"http://127.0.0.1:{srv.server_port}/v1",
                "--min-interval", "0", "--max-calls", "2",
                "--workdir", os.path.join(d, "w"),
            ],
            capture_output=True, text=True, env=env, timeout=60,
        )
    finally:
      srv.shutdown()
      srv.server_close()
    self.assertIn("=== RESULT ===", p.stdout, p.stdout[-1000:] + p.stderr[-1000:])
    res_json = json.loads(p.stdout.split("=== RESULT ===", 1)[1].split("workdir kept", 1)[0])
    self.assertEqual(res_json["model"], "deepseek-chat")
    # The banner and the RESULT both report the arm from --no-verify (kills
    # negate_drop on run_local.py `not args.no_verify`).
    self.assertIn("verify=False", p.stdout)
    self.assertFalse(res_json["verify"])
    self.assertEqual(res_json["tokens"]["cached"], 400)
    self.assertEqual(captured[0]["max_completion_tokens"], 8192)
    self.assertNotIn("reasoning_effort", captured[0])

  def test_run_local_import_pins_repo_root_at_sys_path_front(self):
    """Kills int_const 0->1 on run_local.py `sys.path.insert(0, HERE)`."""
    import importlib.util
    root = os.path.abspath(ROOT)
    saved = list(sys.path)
    try:
      # Drop every entry that resolves to the repo root, then execute a fresh copy
      # of the module from disk (no reload: the file is no longer on sys.path):
      # its import-time sys.path.insert must put HERE at index 0, not 1.
      sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != root]
      self.assertNotIn(root, [os.path.abspath(p or os.getcwd()) for p in sys.path])
      self.assertTrue(sys.path, "sys.path must never be empty")
      spec = importlib.util.spec_from_file_location(
          "run_local_path_probe", os.path.join(root, "run_local.py"))
      mod = importlib.util.module_from_spec(spec)
      spec.loader.exec_module(mod)
      self.assertEqual(os.path.abspath(sys.path[0]), root)
    finally:
      sys.path[:] = saved

  def test_parse_mcp_server_rejects_empty_name_and_command_and_splits_args(self):
    """Kills boolop Or->And and negate_drop mutants in parse_mcp_server."""
    # Empty NAME with a valid separator must raise the NAME=COMMAND message
    # (kills Or->And on `not sep or not name.strip()` and the negate_drop on
    # `not name.strip()`).
    with self.assertRaisesRegex(ValueError, "expected NAME=COMMAND"):
      run_local.parse_mcp_server("=python -m mod")
    with self.assertRaisesRegex(ValueError, "expected NAME=COMMAND"):
      run_local.parse_mcp_server("   =echo hi")
    # A missing separator must hit the separator guard, not the later empty-parts
    # guard (kills Or->And and the negate_drop on `not sep`).
    with self.assertRaisesRegex(ValueError, "expected NAME=COMMAND"):
      run_local.parse_mcp_server("no-separator-here")
    # Valid spec: command is parts[0] and args are parts[1:] (kills int_const
    # 0->1 and 1->0 on line 39) and a non-empty argv must not trip the empty-parts
    # guard (kills negate_drop on `not parts`).
    spec = run_local.parse_mcp_server("srv=python -m mod --flag")
    self.assertEqual(
        spec, {"name": "srv", "command": "python", "args": ["-m", "mod", "--flag"]})
    # Whitespace-only command raises the empty-parts message (kills the other
    # direction of the `not parts` negate_drop, which would IndexError instead).
    with self.assertRaisesRegex(ValueError, "no command after '='"):
      run_local.parse_mcp_server("srv=   ")

  def test_mcp_servers_from_env_blank_and_shape_guards(self):
    """Kills negate_drop mutants on the blank-raw guard in mcp_servers_from_env."""
    self.assertEqual(run_local.mcp_servers_from_env(None), [])
    self.assertEqual(run_local.mcp_servers_from_env(""), [])
    # Whitespace-only raw must short-circuit to [] (kills dropping `not` on
    # `not raw.strip()`, which would json.loads("   ") and raise).
    self.assertEqual(run_local.mcp_servers_from_env("   \t "), [])
    spec = {"name": "a", "command": "x", "args": ["--y"]}
    self.assertEqual(run_local.mcp_servers_from_env(json.dumps([spec])), [spec])
    with self.assertRaises(ValueError):
      run_local.mcp_servers_from_env('{"name": "a"}')
    with self.assertRaises(ValueError):
      run_local.mcp_servers_from_env("[1, 2]")

  def test_run_local_main_body_in_process_with_fake_serve(self):
    """Kills surviving main()-body mutants in run_local.py lines 130-148.

    Runs main() in-process with a fake `serve` module so nothing touches the
    network: pins dirs_exist_ok=True (copytree merge), the timeout minutes->seconds
    arithmetic, the verify banner flag, the mcp_servers line join, flush=True on
    every banner/stop print, and the `final_message or ""` fallback.
    """

    def make_task(root):
      task = os.path.join(root, "task")
      os.makedirs(os.path.join(task, "data"))
      with open(os.path.join(task, "data", "input.txt"), "w", encoding="utf-8") as fh:
        fh.write("from-task")
      with open(os.path.join(task, "instruction.md"), "w", encoding="utf-8") as fh:
        fh.write("work in {workdir}")
      return task

    def run_main(argv, solve):
      sessions = []
      fake_serve = types.ModuleType("serve")

      async def _solve(session):
        sessions.append(session)
        solve(session)

      fake_serve.solve = _solve
      prints = []

      def fake_print(*a, **kw):
        prints.append((a, kw))

      with mock.patch.dict(sys.modules, {"serve": fake_serve}), \
          mock.patch.object(sys, "argv", ["run_local.py"] + argv), \
          mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gm-test", "PELE_MCP_SERVERS": ""}), \
          mock.patch("builtins.print", fake_print):
        rc = run_local.main()
      return rc, prints, sessions

    def result_of(prints):
      for a, _kw in prints:
        if a and isinstance(a[0], str) and a[0].lstrip().startswith("{") and "final_message" in a[0]:
          return json.loads(a[0])
      raise AssertionError(f"no RESULT json printed: {prints!r}")

    with tempfile.TemporaryDirectory() as tmp:
      task = make_task(tmp)
      # A pre-existing workdir whose data/ already exists: copytree must merge
      # (kills bool_const True->False on `dirs_exist_ok=True` of line 131).
      workdir = os.path.join(tmp, "wd")
      os.makedirs(os.path.join(workdir, "data"))
      with open(os.path.join(workdir, "data", "keep.txt"), "w", encoding="utf-8") as fh:
        fh.write("keep")

      with mock.patch.object(run_local.tempfile, "mkdtemp", lambda **kw: workdir):
        rc, prints, sessions = run_main(
            ["--task", task, "--provider", "gemini", "--timeout-min", "1",
             "--max-calls", "7", "--mcp-server", "srv=echo hi", "--keep"],
            lambda s: setattr(s, "final_message", "FINAL-ANSWER"),
        )

      self.assertEqual(rc, 0, prints)
      self.assertEqual(len(sessions), 1)
      session = sessions[0]
      # 1 minute -> 60 seconds (kills binop Mult->Div on `int(args.timeout_min * 60)`).
      self.assertEqual(session.limits, {"agent_timeout_sec": 60})
      self.assertEqual(session.mcp_servers,
                       [{"name": "srv", "command": "echo", "args": ["hi"]}])
      self.assertIn(workdir, session.instruction)

      banner = [p for p in prints if p[0] and isinstance(p[0][0], str) and p[0][0].startswith("task=")]
      self.assertEqual(len(banner), 1, prints)
      self.assertIn("verify=True", banner[0][0][0])
      self.assertIn("max_calls=7", banner[0][0][0])
      # flush=True on the banner (kills bool_const True->False on line 137).
      self.assertIs(banner[0][1].get("flush"), True)

      mcp_line = [p for p in prints if p[0] and p[0][0] == "mcp_servers=srv"]
      self.assertEqual(len(mcp_line), 1, prints)
      # flush=True on the mcp_servers line (line 139).
      self.assertIs(mcp_line[0][1].get("flush"), True)

      res = result_of(prints)
      # A non-empty final_message survives (kills boolop Or->And on line 148).
      self.assertEqual(res["final_message"], "FINAL-ANSWER")
      self.assertIs(res["verify"], True)
      self.assertIsNone(res["error"])
      # dirs_exist_ok=True merged instead of clobbering/failing.
      self.assertEqual(sorted(os.listdir(os.path.join(workdir, "data"))),
                       ["input.txt", "keep.txt"])

    with tempfile.TemporaryDirectory() as tmp:
      task = make_task(tmp)
      workdir = os.path.join(tmp, "wd2")

      def boom(_session):
        raise RuntimeError("boom")

      rc, prints, sessions = run_main(
          ["--task", task, "--provider", "gemini", "--no-verify", "--workdir", workdir],
          boom,
      )
      self.assertEqual(rc, 1)
      self.assertEqual(len(sessions), 1)

      banner = [p for p in prints if p[0] and isinstance(p[0][0], str) and p[0][0].startswith("task=")]
      self.assertEqual(len(banner), 1, prints)
      self.assertIn("verify=False", banner[0][0][0])
      stops = [p for p in prints if p[0] and p[0][0] == "agent loop stopped:"]
      self.assertEqual(len(stops), 1, prints)
      self.assertIn("RuntimeError: boom", stops[0][0][1])
      # flush=True on the stop line (kills bool_const True->False on line 145).
      self.assertIs(stops[0][1].get("flush"), True)
      # No MCP servers configured => no mcp_servers= line.
      self.assertFalse(any(p[0] and p[0][0] == "mcp_servers=" for p in prints), prints)

      res = result_of(prints)
      self.assertEqual(res["error"], "RuntimeError: boom")
      self.assertEqual(res["final_message"], "")

  def test_run_local_main_writes_out_into_existing_dir_and_removes_temp_workdir(self):
    """Kills the surviving run_local.py bool_const mutants at lines 159 and 166.

    - line 159 `os.makedirs(..., exist_ok=True)`: `--out` into a folder that
      already exists must merge instead of raising FileExistsError.
    - line 166 `shutil.rmtree(workdir, ignore_errors=True)`: the default cleanup
      (no --keep, no --workdir) must ignore errors so a leftover file that cannot
      be deleted never turns a finished run into a crash.
    """
    def make_task(root):
      task = os.path.join(root, "task")
      os.makedirs(os.path.join(task, "data"))
      with open(os.path.join(task, "data", "input.txt"), "w", encoding="utf-8") as fh:
        fh.write("from-task")
      with open(os.path.join(task, "instruction.md"), "w", encoding="utf-8") as fh:
        fh.write("work in {workdir}")
      return task

    fake_serve = types.ModuleType("serve")

    async def _solve(session):
      session.final_message = "DONE"

    fake_serve.solve = _solve

    with tempfile.TemporaryDirectory() as tmp:
      task = make_task(tmp)
      workdir = os.path.join(tmp, "wd")
      os.makedirs(workdir)
      out_dir = os.path.join(tmp, "out")
      os.makedirs(out_dir)  # pre-existing: exist_ok=False would raise here
      out_path = os.path.join(out_dir, "result.json")
      rmtree_calls = []

      def fake_rmtree(path, ignore_errors=False, **kw):
        rmtree_calls.append((path, ignore_errors))

      with mock.patch.dict(sys.modules, {"serve": fake_serve}), \
          mock.patch.object(sys, "argv", [
              "run_local.py", "--task", task, "--provider", "gemini",
              "--out", out_path]), \
          mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gm-test", "PELE_MCP_SERVERS": ""}), \
          mock.patch.object(run_local.tempfile, "mkdtemp", lambda **kw: workdir), \
          mock.patch.object(run_local.shutil, "rmtree", fake_rmtree), \
          mock.patch("builtins.print", lambda *a, **kw: None):
        rc = run_local.main()

      self.assertEqual(rc, 0)
      with open(out_path, encoding="utf-8") as fh:
        written = json.load(fh)
      self.assertEqual(written["final_message"], "DONE")
      # Default cleanup removed the temp workdir with ignore_errors=True.
      self.assertEqual(rmtree_calls, [(workdir, True)])

  def test_serve_system_prompt_mandates_call_batching(self):
    """Pins the PELE call-efficiency guidance (parallel calls, batch args, no repeats)."""
    src = Path(os.path.join(ROOT, "serve.py")).read_text(encoding="utf-8")
    self.assertIn('SYSTEM = """', src)
    system_block = src.split('SYSTEM = """', 1)[1].split('"""', 1)[0].lower()
    self.assertIn("parallel", system_block)
    self.assertIn("same turn", system_block)
    self.assertIn("batch", system_block)
    self.assertIn("identical arguments", system_block)
    self.assertIn("{mcp}", system_block)

  def test_serve_surfaces_mcp_server_instructions_guidance(self):
    """MCP `initialize.instructions` must reach the system prompt (no extra call)."""
    serve_src = Path(os.path.join(ROOT, "serve.py")).read_text(encoding="utf-8")
    self.assertIn('result.get("instructions")', serve_src)
    # Both MCP transports record the server's guidance during the handshake.
    self.assertEqual(
        serve_src.count("_server_instructions(await self.initialize())"), 2)
    # The guidance is appended in direct mode and in catalog mode alike.
    self.assertIn("MCP_DIRECT + self.guidance_prompt()", serve_src)
    self.assertIn('MCP_CATALOG.format(catalog=self.catalog) + self.guidance_prompt()', serve_src)
    self.assertIn("MCP_GUIDANCE.format(guidance=self.guidance)", serve_src)
    calc_src = Path(os.path.join(ROOT, "tools", "pele_calc_mcp.py")).read_text(encoding="utf-8")
    self.assertIn('"instructions": INSTRUCTIONS', calc_src)

  def test_pele_improve_loop_keep_discard_and_prompt(self):
    import pele_improve_loop  # noqa: E402
    base = {"gate_ok": True, "py_pit_bps": 9000, "live_pele": {"mean_score": 1.0, "total_calls": 18}}
    # Reject regression
    ok_reg, _ = pele_improve_loop.score_candidate(base, {"gate_ok": True, "py_pit_bps": 8800})
    self.assertFalse(ok_reg)
    # Reject taint
    ok_t, _ = pele_improve_loop.score_candidate(base, {"gate_ok": True, "py_pit_bps": 9500, "taints": ["taint"]})
    self.assertFalse(ok_t)
    # Accept py_pit improvement
    ok_pit, why = pele_improve_loop.score_candidate(base, {"gate_ok": True, "py_pit_bps": 9375, "py_pit_flaky": 0})
    self.assertTrue(ok_pit, why)
    # Accept fewer live PELE calls at score 1.0
    ok_eff, why2 = pele_improve_loop.score_candidate(
        base, {"gate_ok": True, "py_pit_bps": 9000, "live_pele": {"mean_score": 1.0, "total_calls": 12}},
    )
    self.assertTrue(ok_eff, why2)
    prompt = pele_improve_loop.build_hypothesis_prompt("conservative-repair", 1, base, ["round 0: no change"])
    self.assertIn("conservative-repair", prompt)
    self.assertIn("9000 bps", prompt)

  def test_independent_reviewer_verdict_and_readonly_cmd(self):
    import pele_improve_loop  # noqa: E402
    from pathlib import Path
    # Approve only on strict JSON APPROVE with empty blocking_issues
    ok, msg = pele_improve_loop.parse_review_verdict(
        '```json\n{"verdict": "APPROVE", "summary": "Clean test additions", "blocking_issues": []}\n```'
    )
    self.assertTrue(ok, msg)
    self.assertIn("Clean", msg)
    # Fail-closed on REQUEST_CHANGES, blocking_issues, or non-JSON
    ok2, _ = pele_improve_loop.parse_review_verdict(
        '{"verdict": "REQUEST_CHANGES", "summary": "Weakened check", "blocking_issues": ["line 42"]}'
    )
    self.assertFalse(ok2)
    ok3, _ = pele_improve_loop.parse_review_verdict(
        '{"verdict": "APPROVE", "summary": "ok", "blocking_issues": ["blocker"]}'
    )
    self.assertFalse(ok3)
    ok4, _ = pele_improve_loop.parse_review_verdict("looks good to me")
    self.assertFalse(ok4)
    # Reviewer CLI must be strictly read-only (no --allow-write, no --allow-bash)
    rcmd = auto_improve.build_alien_harness_reviewer_cmd(
        "/usr/local/bin/alien-harness", Path("/tmp/wt"), "/tmp/db",
        "deepseek", "deepseek-flash", "openai", "http://127.0.0.1:9999/v1", "DEEPSEEK_API_KEY",
    )
    self.assertNotIn("--allow-write", rcmd)
    self.assertNotIn("--allow-bash", rcmd)
    self.assertIn("--max-turns", rcmd)
    self.assertGreaterEqual(len(pele_improve_loop.AUTO_PIT_CASCADE), 4)
    # Upstream tony-aikit/* must ALWAYS be refused by _pr_and_merge_to_main
    m_ok, p_ok, url, note = pele_improve_loop._pr_and_merge_to_main(
        "improve/test", "0" * 40, Path("/tmp/nonexistent"), "origin", "tony-aikit/aikit-pele-harness", "t", "b",
    )
    self.assertFalse(m_ok)
    self.assertFalse(p_ok)
    self.assertEqual(url, "")
    self.assertIn("tony-aikit", note)

  def test_pit_saturation_cache_fingerprint_and_16_modules(self):
    import pele_improve_loop  # noqa: E402
    from pathlib import Path
    self.assertEqual(len(pele_improve_loop.AUTO_PIT_CASCADE), 16)
    with tempfile.TemporaryDirectory() as td:
      p = Path(td)
      (p / "tools").mkdir()
      (p / "tests").mkdir()
      (p / "verify.py").write_text("x = 1\n", encoding="utf-8")
      (p / "tools" / "py_pit.py").write_text("y = 2\n", encoding="utf-8")
      (p / "tests" / "test_verify_paths.py").write_text("t1\n", encoding="utf-8")
      (p / "tests" / "test_verify_formats.py").write_text("t2\n", encoding="utf-8")
      fp1 = pele_improve_loop._pit_fingerprint(p, "verify.py")
      (p / "verify.py").write_text("x = 2\n", encoding="utf-8")
      fp2 = pele_improve_loop._pit_fingerprint(p, "verify.py")
      self.assertNotEqual(fp1, fp2)
      cpath = p / "pit_cache.json"
      pele_improve_loop._save_pit_cache({"verify.py": fp2}, cpath)
      self.assertEqual(pele_improve_loop._load_pit_cache(cpath).get("verify.py"), fp2)

  def test_auto_improve_survivor_kill_table(self):
    """Table-driven killers for surviving auto_improve mutants: harness-bin lookup, taint guards,
    git error prefix and nested-repository refusal."""
    # _alien_harness_bin: env -> shutil.which -> HOME fallback (kills Or->And and Div->Mult).
    base_env = {k: v for k, v in os.environ.items() if k != "ALIEN_HARNESS_BIN"}
    harness_rows = [
        ("env wins", {"ALIEN_HARNESS_BIN": "/custom/alien-harness"}, None, "/custom/alien-harness"),
        ("which second", {"ALIEN_HARNESS_BIN": ""}, "/usr/bin/alien-harness", "/usr/bin/alien-harness"),
        ("home fallback", {"ALIEN_HARNESS_BIN": ""}, None,
         str(auto_improve.HOME / ".local" / "bin" / "alien-harness")),
    ]
    for name, env, which_val, expected in harness_rows:
      with self.subTest(bin=name), \
          mock.patch.dict(os.environ, {**base_env, **env}, clear=True), \
          mock.patch.object(auto_improve.shutil, "which", return_value=which_val):
        self.assertEqual(auto_improve._alien_harness_bin(), expected, name)

    # _alien_pit_bin: env -> shutil.which -> HOME fallback (kills Or->And and Div->Mult).
    base_pit_env = {k: v for k, v in os.environ.items() if k != "ALIEN_PIT_BIN"}
    pit_rows = [
        ("env wins", {"ALIEN_PIT_BIN": "/custom/alien-pit"}, None, "/custom/alien-pit"),
        ("which second", {"ALIEN_PIT_BIN": ""}, "/usr/bin/alien-pit", "/usr/bin/alien-pit"),
        ("home fallback", {"ALIEN_PIT_BIN": ""}, None,
         str(auto_improve.HOME / ".local" / "bin" / "alien-pit")),
    ]
    for name, env, which_val, expected in pit_rows:
      with self.subTest(pit=name), \
          mock.patch.dict(os.environ, {**base_pit_env, **env}, clear=True), \
          mock.patch.object(auto_improve.shutil, "which", return_value=which_val):
        self.assertEqual(auto_improve._alien_pit_bin(), expected, name)

    # _run_alien_harness_rpc: no-binary dict, non-executable binary, default trust flag off and
    # payload framing (kills bool_const, Or->And on the exec check, and Add->Sub in the join).
    with tempfile.TemporaryDirectory() as rpc_td:
      missing = str(Path(rpc_td) / "no-such-alien-harness")
      with mock.patch.object(auto_improve, "_alien_harness_bin", return_value=missing):
        self.assertEqual(
            auto_improve._run_alien_harness_rpc(["/graph"]),
            {"available": False, "error": f"alien-harness not found at {missing}"})
      not_exec = Path(rpc_td) / "alien-harness"
      not_exec.write_text("#!/bin/sh\n", encoding="utf-8")
      os.chmod(not_exec, 0o644)
      dead_proc = types.SimpleNamespace(returncode=126, stdout="")
      with mock.patch.object(auto_improve, "_alien_harness_bin", return_value=str(not_exec)), \
          mock.patch.object(auto_improve.proc_tree, "run", return_value=dead_proc):
        self.assertFalse(auto_improve._run_alien_harness_rpc(["/graph"])["available"])
      exe = Path(rpc_td) / "alien-harness-exe"
      exe.write_text("#!/bin/sh\n", encoding="utf-8")
      os.chmod(exe, 0o755)
      fake_proc = types.SimpleNamespace(
          returncode=0,
          stdout=json.dumps({"type": "message_update",
                             "assistantMessageEvent": {"type": "text_end", "content": "ok"}}) + "\n")
      with mock.patch.object(auto_improve, "_alien_harness_bin", return_value=str(exe)), \
          mock.patch.object(auto_improve.proc_tree, "run", return_value=fake_proc) as rpc_run:
        res = auto_improve._run_alien_harness_rpc(["/graph"])
        cmd = rpc_run.call_args[0][0]
        self.assertNotIn("--trust-repo-hooks", cmd)
        self.assertEqual(cmd[0], str(exe))
        self.assertEqual(rpc_run.call_args[1]["input"],
                         json.dumps({"type": "prompt", "message": "/graph"}) + "\n")
        self.assertEqual(res, {"available": True, "binary": str(exe), "returncode": 0,
                               "replies": {"/graph": "ok"}})
        rpc_run.reset_mock()
        auto_improve._run_alien_harness_rpc(["/graph"], trust_repo_hooks=True)
        self.assertIn("--trust-repo-hooks", rpc_run.call_args[0][0])

    # check_verifier_taint: nested protected names, and the results/*.json conjunction.
    taint_rows = [
        (["nested/deep/AGENTS.md"], ["taint: edited protected file nested/deep/AGENTS.md"]),
        (["sub/ruff.toml"], ["taint: edited protected file sub/ruff.toml"]),
        (["results/notes.txt"], []),
        (["docs/data.json"], []),
        (["results/dev-scores.json"],
         ["taint: modified published competition evidence results/dev-scores.json without measured run"]),
    ]
    for paths, expected in taint_rows:
      with self.subTest(taint=paths):
        self.assertEqual(auto_improve.check_verifier_taint(paths), expected)

    clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PELE_IMPROVE_KILL"))}
    git_env = {
        **clean, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
    }

    def git_run(cwd, *args):
      return subprocess.run(["git", "-C", str(cwd), *args], env=git_env, capture_output=True, text=True, check=True).stdout.strip()

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "repo"
      repo.mkdir()
      git_run(repo, "init", "-q", "-b", "main")
      (repo / "a.txt").write_text("1\n")
      git_run(repo, "add", "-A")
      git_run(repo, "commit", "-qm", "base")
      base = git_run(repo, "rev-parse", "HEAD")
      # A failing git call names the failing subcommand (kills int_const args[0] 0->1).
      with self.assertRaisesRegex(RuntimeError, r"^git read-tree: "):
        auto_improve.collect_changes(repo, repo, "0" * 40)
      # An embedded git repository cannot be reviewed (kills int_const split(" ")[1] 1->0).
      nested = repo / "nested"
      nested.mkdir()
      git_run(nested, "init", "-q", "-b", "main")
      (nested / "n.txt").write_text("n\n")
      git_run(nested, "add", "-A")
      git_run(nested, "commit", "-qm", "nested")
      with self.assertRaisesRegex(RuntimeError, "nested git repository"):
        auto_improve.collect_changes(repo, repo, base)

  def test_probe_ecosystem_harnesses_exact_paths_and_head_edges(self):
    """Kills Div->Mult in probe_ecosystem_harnesses path joins (alien-harness, alien-pit,
    pit-flaky-mcp, TTHE, vACT, oss-maintainer-agent) and covers present/non-repo/absent edges."""
    with tempfile.TemporaryDirectory() as td:
      scratch = Path(td) / "scratch"
      expected = [
          ("alien", scratch / "alienlang" / "alien"),
          ("alien-harness", scratch / "alienlang" / "alien-harness"),
          ("alien-sci", scratch / "alienlang" / "alien-sci"),
          ("alien-pit", scratch / "alien-pit"),
          ("pit-flaky-mcp", scratch / "pit-flaky-mcp"),
          ("TTHE", scratch / "TTHE"),
          ("vACT", scratch / "vACT"),
          ("oss-maintainer-agent", scratch / "oss-maintainer-agent"),
          ("herdr-jev", scratch / "herdr-jev"),
      ]
      paths_by_name = dict(expected)
      # Only TTHE is a valid git repo; alien-pit exists but git fails there; the rest are absent.
      (scratch / "TTHE").mkdir(parents=True)
      (scratch / "alien-pit").mkdir()
      calls = []

      def fake_run(cmd, **kw):
        calls.append((list(cmd), kw))
        if cmd == ["git", "-C", str(scratch / "TTHE"), "rev-parse", "--short", "HEAD"]:
          return types.SimpleNamespace(returncode=0, stdout="abc1234\n")
        return types.SimpleNamespace(returncode=128, stdout="")

      with mock.patch.object(auto_improve, "SCRATCH", scratch), \
          mock.patch.object(auto_improve, "DEFAULT_ALIEN_DIR", paths_by_name["alien"]), \
          mock.patch.object(auto_improve, "DEFAULT_ALIEN_SCI_DIR", paths_by_name["alien-sci"]), \
          mock.patch.object(auto_improve.subprocess, "run", side_effect=fake_run):
        out = auto_improve.probe_ecosystem_harnesses()

      self.assertEqual(list(out.keys()), [name for name, _ in expected])
      present = {"alien-pit", "TTHE"}
      for name, path in expected:
        with self.subTest(entry=name):
          self.assertEqual(out[name]["path"], str(path))
          self.assertEqual(out[name]["present"], name in present)
      self.assertEqual(out["TTHE"]["head"], "abc1234")
      self.assertIsNone(out["alien-pit"]["head"])
      self.assertIsNone(out["vACT"]["head"])
      self.assertIsNone(out["alien"]["head"])
      # git is probed only for existing directories, in declaration order, with capture/text flags.
      self.assertEqual([c[0] for c in calls], [
          ["git", "-C", str(scratch / "alien-pit"), "rev-parse", "--short", "HEAD"],
          ["git", "-C", str(scratch / "TTHE"), "rev-parse", "--short", "HEAD"],
      ])
      for _, kw in calls:
        self.assertTrue(kw.get("capture_output"))
        self.assertTrue(kw.get("text"))

  def test_run_py_pit_gate_default_signature_and_kwargs(self):
    """Kills int_const k_runs 1->0 (and pins the other literal kwargs) in run_py_pit_gate."""
    captured = {}

    def fake_suite(**kw):
      captured.update(kw)
      return {"verdict": "PASS", "score_bps": 9000}

    with mock.patch.object(auto_improve.py_pit, "run_mutation_suite", side_effect=fake_suite):
      out = auto_improve.run_py_pit_gate()
    self.assertEqual(out, {"verdict": "PASS", "score_bps": 9000})
    self.assertEqual(captured.get("target_rel"), "verify.py")
    self.assertEqual(captured.get("k_runs"), 1)
    self.assertEqual(captured.get("max_mutants"), 0)
    self.assertEqual(captured.get("jobs"), 4)
    self.assertEqual(captured.get("timeout_sec"), 20.0)
    self.assertEqual(captured.get("repo_root"), auto_improve.ROOT)
    self.assertTrue(str(captured.get("test_cmd")).endswith(
        "-m unittest tests/test_verify_paths.py tests/test_verify_formats.py"))

  def test_run_alien_pit_gate_skip_guard_and_existing_build_dir(self):
    """Kills boolop And->Or on the binary guard and bool_const exist_ok=True->False on mkdir."""
    with tempfile.TemporaryDirectory() as td:
      troot = Path(td) / "root"
      (troot / "build").mkdir(parents=True)  # pre-existing build/: exist_ok must stay True
      alien_dir = Path(td) / "alien"
      alien_dir.mkdir()
      pit = Path(td) / "alien-pit"
      pit.write_text("#!/bin/sh\n")
      alien_bin = alien_dir / "build" / "alien"
      calls = []

      def fake_run(cmd, **kw):
        calls.append((list(cmd), kw))
        return types.SimpleNamespace(returncode=0, stdout="")

      with mock.patch.object(auto_improve, "ROOT", troot), \
          mock.patch.object(auto_improve, "_alien_pit_bin", return_value=str(pit)), \
          mock.patch.object(auto_improve.proc_tree, "run", side_effect=fake_run), \
          mock.patch.dict(os.environ, {"ALIEN_DIR": str(alien_dir)}):
        # alien-pit present but alien binary absent -> must SKIP without running anything.
        self.assertEqual(auto_improve.run_alien_pit_gate()["status"], "SKIP")
        self.assertEqual(calls, [])
        alien_bin.parent.mkdir(parents=True)
        alien_bin.write_text("#!/bin/sh\n")
        out = auto_improve.run_alien_pit_gate()
      self.assertEqual(out["status"], "PASS")
      self.assertEqual(out["returncode"], 0)
      self.assertEqual(out["summary"], {})
      self.assertEqual(len(calls), 1)
      cmd, kw = calls[0]
      self.assertEqual(cmd[0], str(pit))
      self.assertEqual(cmd[1], "run")
      self.assertEqual(kw.get("cwd"), str(troot))

  def test_run_alien_pit_gate_skips_when_pit_bin_missing(self):
    """Reverse And->Or edge: alien binary present, alien-pit absent -> still SKIP."""
    with tempfile.TemporaryDirectory() as td:
      troot = Path(td) / "root"
      troot.mkdir()
      alien_dir = Path(td) / "alien"
      alien_bin = alien_dir / "build" / "alien"
      alien_bin.parent.mkdir(parents=True)
      alien_bin.write_text("#!/bin/sh\n")
      calls = []

      def fake_run(cmd, **kw):
        calls.append(list(cmd))
        return types.SimpleNamespace(returncode=0, stdout="")

      with mock.patch.object(auto_improve, "ROOT", troot), \
          mock.patch.object(auto_improve, "_alien_pit_bin", return_value=str(Path(td) / "no-pit")), \
          mock.patch.object(auto_improve.proc_tree, "run", side_effect=fake_run), \
          mock.patch.dict(os.environ, {"ALIEN_DIR": str(alien_dir)}):
        out = auto_improve.run_alien_pit_gate()
      self.assertEqual(out["status"], "SKIP")
      self.assertEqual(calls, [])

  def test_build_tthe_proposals_py_survivors_and_ice_ranking(self):
    """Kills boolop Or->And on `survivors or []` and Div->Mult on round(9 * 9 / 2, 1)."""
    audit = {
        "py_pit_verify": {"survivors": [
            {"line": 12, "kind": "compare", "description": "LtE->Lt"},
            {"line": 34, "kind": "boolop", "description": "And->Or"},
        ]},
        "alien_pit": {"summary": {"survived": 3, "score_bps": 9100}},
    }
    props = auto_improve.build_tthe_proposals(audit)
    py_props = [p for p in props if p["title"].startswith("Kill 2 surviving py_pit")]
    self.assertEqual(len(py_props), 1)
    py_p = py_props[0]
    self.assertEqual(py_p["role"], "conservative-repair")
    self.assertEqual(py_p["ice"], 40.5)
    self.assertEqual(py_p["evidence"], ["L12 compare LtE->Lt", "L34 boolop And->Or"])
    self.assertEqual(py_p["tier"], "Tier-3")
    alien_props = [p for p in props if p["title"].startswith("Kill 3 surviving alien-pit")]
    self.assertEqual(len(alien_props), 1)
    self.assertEqual(alien_props[0]["ice"], 40.5)
    self.assertEqual(alien_props[0]["evidence"], ["score_bps=9100"])
    # Fixed proposer branches are always present and the list is ranked by ice descending.
    roles = {p["role"] for p in props}
    self.assertIn("independent-exploration", roles)
    self.assertIn("adversarial-audit", roles)
    ices = [p["ice"] for p in props]
    self.assertEqual(ices, sorted(ices, reverse=True))

  def test_run_synthetic_public_benchmark_diaphragm_shear_ok_boundary(self):
    """Kills compare LtE->Lt: unit shear exactly equal to allowable must be shear_ok=True."""
    dpath = Path(auto_improve.ROOT) / "tasks" / "diaphragm-mini" / "data" / "diaphragm.json"
    allow = json.loads(dpath.read_text())["allowable_unit_shear_kN_per_m"]
    captured = {}

    def fake_grade(task_name, workdir):
      captured[task_name] = json.loads(
          (Path(workdir) / "output" / "results.json").read_text())
      return {"task": task_name, "score": 1.0}

    with mock.patch.object(auto_improve.pele_calc_mcp, "eng_seismic_elf",
                           return_value={"Cs_governing": 0.119, "base_shear_kN": 500.0}), \
        mock.patch.object(auto_improve.pele_calc_mcp, "eng_diaphragm_lateral",
                          return_value={
                              "end_reaction_shear_kN": 250.0,
                              "unit_shear_kN_per_m": allow,  # exact boundary equality
                              "max_diaphragm_moment_kNm": 900.0,
                              "chord_force_kN": 100.0,
                          }), \
        mock.patch.object(auto_improve, "_grade_task", side_effect=fake_grade):
      out = auto_improve.run_synthetic_public_benchmark()
    self.assertEqual(set(captured), {"beam-mini", "footing-mini", "diaphragm-mini"})
    payload = captured["diaphragm-mini"]
    self.assertEqual(payload["unit_shear_kN_per_m"], allow)
    self.assertIs(payload["shear_ok"], True)
    self.assertEqual(out["mean_score"], 1.0)
    self.assertIs(out["all_perfect"], True)

  def test_run_alien_pit_gate_mkdir_parents_and_exist_ok_table(self):
    """Kills bool_const parents=True->False and exist_ok=True->False on out_json.parent.mkdir."""
    rows = [
        ("missing_parent_root", False),
        ("preexisting_build_dir", True),
    ]
    for name, pre_create in rows:
      with self.subTest(layout=name), tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        troot = tmp / "root"
        if pre_create:
          (troot / "build").mkdir(parents=True)
        alien_dir = tmp / "alien"
        (alien_dir / "build").mkdir(parents=True)
        (alien_dir / "build" / "alien").write_text("#!/bin/sh\n", encoding="utf-8")
        pit = tmp / "alien-pit"
        pit.write_text("#!/bin/sh\n", encoding="utf-8")
        calls = []

        def fake_run(cmd, **kw):
          calls.append((list(cmd), kw))
          jpath = Path(cmd[cmd.index("--json") + 1])
          jpath.write_text(json.dumps({"summary": {"score_bps": 10000}}), encoding="utf-8")
          return types.SimpleNamespace(returncode=0, stdout="")

        with mock.patch.object(auto_improve, "ROOT", troot), \
            mock.patch.object(auto_improve, "_alien_pit_bin", return_value=str(pit)), \
            mock.patch.object(auto_improve.proc_tree, "run", side_effect=fake_run), \
            mock.patch.dict(os.environ, {"ALIEN_DIR": str(alien_dir)}):
          if not pre_create:
            self.assertFalse(troot.exists(), "root must be absent before the gate creates it")
          out = auto_improve.run_alien_pit_gate()
        self.assertEqual(out["status"], "PASS", (name, out))
        self.assertEqual(out["returncode"], 0, name)
        self.assertEqual(out["summary"], {"score_bps": 10000}, name)
        self.assertTrue((troot / "build").is_dir(), name)
        self.assertEqual(len(calls), 1, name)

  def test_build_tthe_proposals_alien_pit_zero_survivors_boundary(self):
    """Kills compare Gt->GtE on `alien_pit_sum.get('survived', 0) > 0`."""
    audit = {
        "py_pit_verify": {"survivors": []},
        "alien_pit": {"summary": {"survived": 0, "score_bps": 10000}},
    }
    props = auto_improve.build_tthe_proposals(audit)
    self.assertEqual([p["title"] for p in props if "alien-pit" in p["title"]], [])
    self.assertEqual([p["title"] for p in props if "py_pit" in p["title"]], [])
    self.assertEqual({p["role"] for p in props}, {"independent-exploration", "adversarial-audit"})
    # Missing alien_pit / summary blocks must neither raise nor emit an alien-pit proposal.
    for empty in ({}, {"alien_pit": {}}, {"alien_pit": {"summary": None}}):
      with self.subTest(missing=empty):
        rows = auto_improve.build_tthe_proposals(empty)
        self.assertEqual([p["title"] for p in rows if "alien-pit" in p["title"]], [])


if __name__ == "__main__":
  unittest.main()
