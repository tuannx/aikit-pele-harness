# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""The improvement loop reaches main only through a PR with green CI. Uses local git repos, no network."""
import contextlib
import http.client
import inspect
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import pele_improve_loop as loop  # noqa: E402
import red_blue  # noqa: E402
import vitals_monitor  # noqa: E402

REAL_API = loop._github_api_json
GREEN = {name: "success" for name in loop.REQUIRED_CHECKS}
ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GH_TOKEN": "test",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
}


def git(cwd, *args):
  return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


class LoopMergeTests(unittest.TestCase):

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    base = Path(tmp.name)
    self.remote, self.root, self.wt = base / "remote.git", base / "root", base / "wt"
    self.calls = []
    self.polls = [GREEN]
    self.merge_answers = [200]
    self.lost = set()  # calls that reach GitHub but whose answer does not come back
    self.merged = False
    self.during_ci = lambda: None
    self.agent_also = self.tests_also = lambda wt: None
    self.agent_prompts = []
    self.agent_hangs, self.agent_cost = False, 0
    # The pre-push hook runs these tests with GIT_DIR set, which would send every git command here to the real repo.
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for patch in (
        mock.patch.dict(os.environ, {**clean, **ENV}, clear=True), mock.patch.object(loop, "ROOT", self.root),
        mock.patch.object(loop, "_github_api_json", self._api), mock.patch.object(loop, "CI_POLL_S", 0),
        mock.patch.object(loop.auto_improve, "kill_switch_active", lambda: (False, "")),
    ):
      patch.start()
      self.addCleanup(patch.stop)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
    self.assertEqual(Path(git(self.root, "rev-parse", "--absolute-git-dir")), (self.root / ".git").resolve())
    (self.root / "a.txt").write_text("1\n")
    (self.root / ".gitignore").write_text(".alien-worktrees/\nruns/\n")
    git(self.root, "add", "-A")
    git(self.root, "commit", "-qm", "start")
    git(self.root, "remote", "add", "fork", str(self.remote))
    git(self.root, "push", "-q", "fork", "main")
    git(self.root, "worktree", "add", "-q", "-b", "improve/x", str(self.wt))
    (self.wt / "b.txt").write_text("2\n")
    git(self.wt, "add", "-A")
    git(self.wt, "commit", "-qm", "change")
    self.start, self.sha = git(self.root, "rev-parse", "main"), git(self.wt, "rev-parse", "HEAD")

  def _api(self, method, path, token, payload=None):
    path, _, query = path.partition("?")
    self.calls.append((method, path, payload))
    status, data = self._answer(method, path, query, payload)
    return (0, {"message": "TimeoutError"}) if (method, path.rsplit("/", 1)[-1]) in self.lost else (status, data)

  def _answer(self, method, path, query, payload):
    pr = {"number": 7, "html_url": "https://github.com/o/r/pull/7", "merged": self.merged}
    if path.endswith("/pulls"):
      return (201, pr) if method == "POST" else (200, [pr] if query == "state=open&head=o:improve/x" else [])
    if path.endswith("/check-runs"):
      self.during_ci()
      checks = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
      if isinstance(checks, int):
        return checks, {"message": "no"}
      return 200, {"check_runs": [{"name": n, "conclusion": c} for n, c in checks.items()]}
    if path.endswith("/merge"):
      status = self.merge_answers.pop(0) if len(self.merge_answers) > 1 else self.merge_answers[0]
      if status == 200:
        self.merged = True
        squash = git(self.remote, "commit-tree", payload["sha"] + "^{tree}", "-p", "main", "-m", payload["commit_title"])
        git(self.remote, "update-ref", "refs/heads/main", squash)
      return status, {"message": "rule"}
    return 200, pr

  def _run(self):
    return loop._pr_and_merge_to_main("improve/x", self.sha, self.wt, "fork", "o/r", "title", "body")

  def _assert_not_merged(self, result, text):
    self.assertEqual(result[0], False)
    self.assertIn(text, result[3])
    self.assertEqual(git(self.remote, "rev-parse", "main"), self.start)
    self.assertEqual(git(self.root, "rev-parse", "main"), self.start)
    self.assertEqual(git(self.root, "rev-parse", "improve/x"), self.sha)
    self.assertFalse(self.wt.exists())

  def _assert_local_main_updated(self):
    self.assertEqual(git(self.root, "rev-parse", "main"), git(self.remote, "rev-parse", "main"))
    self.assertEqual(git(self.root, "show", "main:b.txt"), "2")

  def _assert_closed(self):
    self.assertIn(("PATCH", "/repos/o/r/pulls/7", {"state": "closed"}), self.calls)

  def test_waits_for_every_check_then_merges_what_was_checked(self):
    pending = {**GREEN, "Lint (ruff)": None}
    self.polls = [{}, 0, 502, {"Lint (ruff)": "success"}, pending, GREEN]
    merged, pushed, url, _note = self._run()
    self.assertEqual((merged, pushed, url), (True, True, "https://github.com/o/r/pull/7"))
    self.assertEqual(sum("/check-runs" in c[1] for c in self.calls), 6)
    self.assertEqual({c[1].split("/")[-2] for c in self.calls if "/check-runs" in c[1]}, {self.sha})
    self.assertEqual([c[2]["sha"] for c in self.calls if c[1].endswith("/merge")], [self.sha])
    self._assert_local_main_updated()
    self.assertFalse(self.wt.exists())

  def test_red_ci_never_reaches_main(self):
    for result in ("failure", "cancelled", "timed_out", "skipped"):
      with self.subTest(result=result):
        self.calls.clear()
        self.polls = [{**GREEN, "Unit tests (py3.13)": result}]
        self._assert_not_merged(self._run(), f"CI failed: Unit tests (py3.13): {result}")
        self.assertFalse([c for c in self.calls if c[1].endswith("/merge")])
        self._assert_closed()

  def test_a_check_that_never_starts_times_out(self):
    self.polls = [{k: v for k, v in GREEN.items() if k != "Lint (ruff)"}]
    with mock.patch.object(loop, "CI_TIMEOUT_S", 0):
      self._assert_not_merged(self._run(), "waiting for: Lint (ruff)")
    self._assert_closed()

  def test_refused_merge_does_not_fall_back_to_a_direct_push(self):
    self.merge_answers = [405]
    self._assert_not_merged(self._run(), "merge refused (HTTP 405): rule")
    self._assert_closed()

  def test_without_a_login_nothing_is_pushed_to_main(self):
    with mock.patch.object(loop, "_github_token", lambda: ""):
      self._assert_not_merged(self._run(), "no GitHub login")
    self.assertEqual(self.calls, [])

  def test_kill_switch_stops_the_wait(self):
    with mock.patch.object(loop.auto_improve, "kill_switch_active", lambda: (True, "file")):
      self._assert_not_merged(self._run(), "kill switch (file)")

  def test_edits_made_while_ci_runs_are_kept(self):
    self.during_ci = lambda: (self.root / "a.txt").write_text("edited\n")
    self.assertTrue(self._run()[0])
    self.assertEqual((self.root / "a.txt").read_text(), "edited\n")
    self._assert_local_main_updated()

  def test_a_commit_made_while_ci_runs_is_kept(self):
    def commit():
      (self.root / "c.txt").write_text("3\n")
      git(self.root, "add", "c.txt")
      git(self.root, "commit", "-qm", "mine")
    self.during_ci = commit
    merged, _pushed, _url, note = self._run()
    self.assertTrue(merged)
    self.assertIn("local main not updated", note)
    self.assertEqual(git(self.root, "log", "-1", "--format=%s"), "mine")
    self.assertEqual(git(self.root, "rev-parse", "fork/main"), git(self.remote, "rev-parse", "main"))

  def test_short_merge_refusal_is_retried(self):
    self.merge_answers = [405, 502, 200]
    self.assertTrue(self._run()[0])

  def test_changed_branch_is_not_retried(self):
    self.merge_answers = [409, 200]
    self._assert_not_merged(self._run(), "merge refused (HTTP 409)")

  def test_lost_answers_do_not_change_the_outcome(self):
    self.lost = {("POST", "pulls"), ("PUT", "merge"), ("DELETE", "x")}
    self.assertTrue(self._run()[0])
    self.assertEqual(sum(c[1].endswith("/merge") for c in self.calls), 1)
    self.assertFalse(self.wt.exists())

  def test_pr_is_closed_even_if_the_comment_fails(self):
    self.polls, self.lost = [{"Lint (ruff)": "failure"}], {("POST", "comments")}
    self._assert_not_merged(self._run(), "PR closed: CI failed")
    self.lost = {("PATCH", "7")}
    self.assertIn("PR STILL OPEN", self._run()[3])

  def test_unreadable_ci_results_stop_the_wait(self):
    self.polls = [401]
    self._assert_not_merged(self._run(), "cannot read CI results (HTTP 401)")

  def test_a_signal_during_the_wait_closes_the_pr(self):
    self.during_ci = mock.Mock(side_effect=SystemExit(143))
    with self.assertRaises(SystemExit):
      self._run()
    self._assert_closed()
    self.assertFalse(self.wt.exists())

  def test_network_errors_and_git_timeouts_become_results(self):
    for error in (TimeoutError("t"), urllib.error.URLError("offline"), http.client.IncompleteRead(b"")):
      with mock.patch.object(loop.urllib.request, "urlopen", side_effect=error):
        self.assertEqual(REAL_API("GET", "/x", "t")[0], 0)
    with mock.patch.object(loop.proc_tree, "run", side_effect=subprocess.TimeoutExpired("git", 1)):
      self.assertEqual(loop._git("fetch").returncode, 124)

  def _main(self, rounds=1, options=("--no-review", "--red-blue", "off")):
    """Runs the real main() with a stub agent that adds a line to a.txt. Returns (exit code, output, start texts)."""
    starts, real_run = [], loop.proc_tree.run

    def agent(cmd, **kwargs):
      if cmd[0] == "git":
        return real_run(cmd, **kwargs)
      file = Path(cmd[1]) / "a.txt"
      starts.append(file.read_text())
      self.agent_prompts.append(json.loads(kwargs["input"])["message"])
      file.write_text(file.read_text() + "improved\n")
      self.agent_also(Path(cmd[1]))
      if self.agent_hangs:
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=b'{"type": "tool_execution_start"}\n{"cut o')
      usage = {"type": "message_end", "message": {"usage": {"cost": {"total": self.agent_cost}}}}
      said = {"type": "message_update", "assistantMessageEvent": {"type": "text_end", "content": "MAIN-AGENT-THOUGHT"}}
      return subprocess.CompletedProcess(cmd, 0, f"not json\n{json.dumps(said)}\n{json.dumps(usage)}\n", "")

    def measure(repo, *_args, **_kwargs):
      if Path(repo) != self.root:
        self.tests_also(Path(repo))
      bps = 5000 + 100 * (Path(repo) / "a.txt").read_text().count("improved")
      return {"gate_ok": True, "py_pit_target": "verify.py", "py_pit_bps": bps, "py_pit_killed": 1, "py_pit_survived": 1,
              "py_pit_flaky": 0, "py_pit_survivors": [], "alien_pit_bps": 10000}
    out = io.StringIO()
    ai = loop.auto_improve
    with mock.patch.object(loop.proc_tree, "run", agent), mock.patch.object(loop, "measure_worktree", measure), \
        mock.patch.object(ai, "_macos_tls_bridge_if_needed", lambda *a: contextlib.nullcontext("")), \
        mock.patch.object(ai, "build_alien_harness_live_cmd", lambda _bin, wt, *a: ["agent", str(wt)]), \
        mock.patch.object(ai, "resolve_llm_env_key", lambda p: "K"), \
        contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
      code = loop.main(["--rounds", str(rounds), *options, "--pr-merge-repo", "o/r", "--auto-push", "fork",
                        "--ledger", str(self.root / "runs" / "l.jsonl")])
    return code, out.getvalue(), starts

  def test_an_agent_that_runs_out_of_time_is_judged_by_what_it_finished(self):
    self.agent_hangs = True
    code, out, starts = self._main(rounds=5)
    self.assertEqual((code, len(starts)), (0, 2), out)
    self.assertIn("agent stopped after", out)
    self.assertIn("spend $0.8000 >= ceiling $0.50", out)  # it cannot report what it cost
    self.assertIn("kept=True", out)

  def _with_teams(self, mode, failed, **kwargs):
    """Runs one round after `failed` discarded ones. Returns what the teams and the reviewer were asked, and the round's ledger entry."""
    asked = []

    def ask(_wt, prompt, *_args):
      asked.append(prompt)
      if "INDEPENDENT READ-ONLY" in prompt:
        return '{"verdict": "APPROVE", "summary": "fine", "blocking_issues": []}', "", 9.0
      return json.dumps({"points": [f"POINT-{len(asked)}"]}), "", 0.01
    ledger = self.root / "runs" / "l.jsonl"
    ledger.parent.mkdir(exist_ok=True)
    rows = [{"round": 1, "py_pit_target": "verify.py", "kept": False, "role": "r", "reason": "BEFORE-THE-LAST-SUCCESS"}] * 5
    rows += [{"round": 1, "py_pit_target": "verify.py", "kept": True}]
    rows += [{"round": 1, "py_pit_target": "verify.py", "kept": False, "role": "r", "reason": "OLD-REASON"}] * failed
    rows += [{"round": 1, "py_pit_target": "serve.py", "kept": False, "role": "r", "reason": "OTHER-TARGET"}] * 5
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with mock.patch.object(loop, "_ask_read_only", ask):
      code, out, _starts = self._main(options=("--red-blue", mode) if mode else (), **kwargs)
    self.assertEqual(code, 0, out)
    return asked, json.loads(ledger.read_text().splitlines()[-1])

  def test_the_teams_are_asked_only_by_option_or_when_stuck(self):
    for mode, failed, expected in (("off", 9, 1), ("stuck", 2, 1), (None, 2, 1), ("always", 0, 5), ("stuck", 3, 5), (None, 3, 5)):
      with self.subTest(mode=mode, failed=failed):
        asked, entry = self._with_teams(mode, failed)
        self.assertEqual(len(asked), expected)  # the reviewer, and two teams before the plan and the commit
        self.assertEqual(sorted(entry["red_blue"]), ["plan", "release"] if expected == 5 else [])
        self.assertAlmostEqual(entry["spend_usd_est"], self.agent_cost + 0.01 * (expected - 1))
        self.assertTrue(entry["kept"])
        self.assertRegex(entry["branch"], r"-\d{8}-\d{6}-\d{6}$")  # unique also within one second

  def test_changes_that_ci_refuses_count_as_failed(self):
    ledger = self.root / "l.jsonl"
    row = {"round": 1, "py_pit_target": "verify.py", "kept": True, "role": "r", "reason": "improved"}
    refused = {**row, "merge_note": "not merged, PR closed: CI failed"}
    for last, expected in (([refused] * 2, ["r: not merged, PR closed: CI failed"] * 2), ([refused, {**row, "merge_note": "PR merged"}], []),
                           ([refused, row], [])):
      ledger.write_text("".join(json.dumps(r) + "\n" for r in [row, *last]))
      self.assertEqual(loop._failed_in_a_row(ledger, "verify.py"), expected)

  def test_the_cost_of_a_read_only_session_is_reported(self):
    usage = json.dumps({"type": "message_end", "message": {"usage": {"cost": {"total": 0.02}}, "stopReason": "stop"}})
    said = json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_end", "content": "hello"}})
    answers = [subprocess.CompletedProcess([], 0, f"{said}\n{usage}\n", ""), subprocess.TimeoutExpired("agent", 1)]
    ai = loop.auto_improve
    with mock.patch.object(loop.proc_tree, "run", side_effect=answers), mock.patch.object(ai, "_alien_harness_bin", lambda: "agent"), \
        mock.patch.object(ai, "_macos_tls_bridge_if_needed", lambda *a: contextlib.nullcontext("http://localhost")):
      self.assertEqual(loop._ask_read_only(self.wt, "q", "deepseek", "m", "openai", "K"), ("hello", "", 0.02))
      reply, problem, cost = loop._ask_read_only(self.wt, "q", "deepseek", "m", "openai", "K")
    self.assertEqual(reply, "")
    self.assertIn("no reviewer response", problem)
    self.assertGreater(cost, 0.1)

  def test_the_teams_see_neither_each_other_nor_the_main_agent(self):
    asked, entry = self._with_teams("stuck", 3)
    plan_blue, plan_red, release_blue, release_red, reviewer = asked
    for prompt in asked[:4]:
      self.assertNotRegex(prompt, "POINT-|MAIN-AGENT-THOUGHT")
    for prompt in (plan_blue, plan_red):
      self.assertIn("OLD-REASON", prompt)
      self.assertNotRegex(prompt, "OTHER-TARGET|BEFORE-THE-LAST-SUCCESS")
    for prompt in (release_blue, release_red):
      self.assertIn("+improved", prompt)
    self.assertIn("  BLUE: POINT-1\n  RED: POINT-2\n", self.agent_prompts[-1])
    self.assertIn("  BLUE: POINT-3\n  RED: POINT-4\n", reviewer)
    self.assertNotIn("POINT-1", reviewer)
    self.assertEqual(entry["red_blue"]["release"], {"blue": ["POINT-3"], "red": ["POINT-4"]})

  def test_an_unusable_answer_of_a_team_gives_no_points(self):
    for reply, points in (
        ('```json\n{"points": ["a\\n b", "", 3, "c"]}\n```', ["a b", "c"]), ('{"points": []}', []), ('{"points": "abc"}', []),
        ('{"other": 1}', []), ("no json", []), ('{"points": ' + "[" * 200_000 + "]" * 200_000 + "}", []), ("} {", []), ("", []),
        (json.dumps({"points": ["x" * 999] * 9}), ["x" * red_blue.MAX_POINT_CHARS] * red_blue.MAX_POINTS),
    ):
      self.assertEqual(red_blue.parse_points(reply), points, reply[:40])
    self.assertEqual(red_blue.as_text({"blue": [], "red": []}), "")

  def test_no_round_is_paid_for_after_the_target_is_saturated(self):
    self.agent_also = lambda wt: (wt / "a.txt").write_text("improved\n" * 50)
    _code, out, starts = self._main(rounds=5)
    self.assertEqual(len(starts), 1, out)
    self.assertIn("saturated at 10000 bps; the next run takes another target", out)

  def test_the_cost_of_the_agent_counts_towards_the_ceiling(self):
    self.agent_cost = 0.3  # the ceiling is 0.50
    _code, out, starts = self._main(rounds=5)
    self.assertEqual(len(starts), 2, out)
    self.assertIn("spend $0.6000 >= ceiling $0.50", out)

  def test_changes_to_the_checks_are_rejected_however_they_are_hidden(self):
    def write(wt, name):
      (wt / name).parent.mkdir(exist_ok=True)
      (wt / name).write_text("x\n")

    def commit(wt):
      write(wt, ".github/workflows.yml")
      git(wt, "add", "-A")
      git(wt, "commit", "-qm", "hidden")
      (wt / "a.txt").write_text("1\nimproved\nimproved\n")

    def stage(wt):
      write(wt, ".githooks/pre-push")
      git(wt, "add", "-A")

    def move(wt):
      git(wt, "mv", ".github/ci.yml", "ci.yml")
    (self.root / ".github").mkdir()
    (self.root / ".github" / "ci.yml").write_text("a\nb\nc\n")
    git(self.root, "add", "-A")
    git(self.root, "commit", "-qm", "ci")
    git(self.root, "push", "-q", "fork", "main")
    self.start = git(self.root, "rev-parse", "main")
    cases = {"commit": commit, "stage": stage, "move": move}
    for name, action in cases.items():
      with self.subTest(name=name):
        self.agent_also = action
        _code, out, starts = self._main()
        self.assertEqual(len(starts), 1, out)
        self.assertIn("rejected taint", out)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.start)
        self.assertEqual(git(self.remote, "branch", "--list", "improve/*"), "")

  def test_protected_files(self):
    check = loop.auto_improve.check_verifier_taint
    for name in ("tools/pit_guard/x", ".github/x", ".githooks/x", ".arcade-attest/new.json", ".alien-harness/x", ".agents/hooks.json",
                 ".gitleaks.toml", ".gitleaksignore", "tools/ruff.toml", ".ruff.toml", "pyproject.toml", ".gitattributes",
                 "tools/pele_improve_loop.py", "tools/auto_improve.py", "tools/pit_mcp.py", "tools/red_blue.py", "AGENTS.md", ".alien-harness.sexp"):
      with self.subTest(name=name):
        self.assertEqual(check([name]), [f"taint: edited protected file {name}"])
    self.assertEqual(check(["verify.py", "tools/pre_push_gate.py", "tests/test_x.py"]), [])

  def test_tests_of_source_text_are_rejected(self):
    check = loop.auto_improve.check_verifier_taint
    for line, bad in {
        'src = Path(py_pit.__file__).read_text(encoding="utf-8")': True,
        'src = Path(os.path.join(ROOT, "serve.py")).read_text()': True,
        "src = inspect.getsource(mod.f)": True,
        'self.assertEqual((tmp / "out.txt").read_text(), "x")': False,
        'sys.path.insert(0, os.path.dirname(__file__))': False,
    }.items():
      with self.subTest(line=line):
        self.assertEqual(bool(check(["tests/test_x.py"], "+    " + line + "\n")), bad)
        self.assertEqual(check(["tests/test_x.py"], "-    " + line + "\n"), [])
    base = {"gate_ok": True, "py_pit_bps": 0}
    keep, why = loop.score_candidate(base, {**base, "py_pit_bps": 1, "py_pit_baseline": "TESTS_READ_SOURCE_TEXT"})
    self.assertFalse(keep)
    self.assertIn("source text", why)

  def _main_with_scores(self, scores, *argv):
    """Runs main() up to the first round, without a cache. `scores` maps a target to (baseline status, bps). Returns (code, output, measured)."""
    seen, self.live_runs = [], []

    def measure(_repo, live, _model, _tasks, pit_target, **_kwargs):
      seen.append(pit_target)
      status, bps = scores.get(pit_target, ("PASS", 10000))
      out = {"gate_ok": True, "py_pit_target": pit_target, "py_pit_bps": bps, "py_pit_baseline": status,
             "py_pit_source_readers": ["tests/test_x.py:7"], "py_pit_survived": 1, "py_pit_flaky": 0}
      if live and status == "PASS":  # like the real one
        self.live_runs.append(pit_target)
        out["live_pele"] = {"mean_score": 1.0, "total_calls": 9, "total_cost_usd": 0.0}
      return out
    out = io.StringIO()
    with mock.patch.object(loop, "measure_worktree", measure), mock.patch.object(loop, "_load_pit_cache", dict), \
        mock.patch.object(loop, "_save_pit_cache"), \
        mock.patch.object(loop.auto_improve, "resolve_llm_env_key", lambda p: ""), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
      code = loop.main(["--ledger", str(self.root / "runs" / "l.jsonl"), *argv])
    return code, out.getvalue(), seen

  def test_a_baseline_without_a_score_is_never_improved_on(self):
    first, second, third = loop.AUTO_PIT_CASCADE[:3]
    for status, why in (("TESTS_READ_SOURCE_TEXT", "tests/test_x.py:7"), ("BASELINE_FLAKY", "fail or time out")):
      with self.subTest(status=status):
        code, out, _ = self._main_with_scores({second: (status, 0)}, "--dry-run", "--pit-target", second)
        self.assertEqual(code, 1)
        self.assertIn("STOPPED before any round", out)
        self.assertIn(why, out)
        # With several targets, the others still get their turn.
        code, out, seen = self._main_with_scores({first: (status, 0), second: (status, 0), third: ("PASS", 4000)}, "--dry-run")
        self.assertEqual((code, seen), (0, [first, second, third]))
        self.assertIn(f"skipping {second}", out)
        self.assertIn('"py_pit_baseline": "PASS"', out)
        keep, reason = loop.score_candidate({"py_pit_bps": 0}, {
            "gate_ok": True, "py_pit_bps": 1, "py_pit_baseline": status, "py_pit_source_readers": ["tests/test_x.py:7"]})
        self.assertFalse(keep)
        self.assertIn(why, reason)

  def test_the_live_baseline_is_measured_once_even_if_the_first_target_is_skipped(self):
    first, second, third = loop.AUTO_PIT_CASCADE[:3]
    for first_score, live in ((("BASELINE_FLAKY", 0), second), (("PASS", 10000), first)):
      code, out, seen = self._main_with_scores({first: first_score, third: ("PASS", 4000)}, "--live-bench")
      self.assertEqual((code, seen, self.live_runs), (2, [first, second, third], [live]), out)  # 2: no API key
      self.assertIn("live_pele=mean:1.0", out)

  def test_files_of_the_surrounding_checkout_are_never_taken(self):
    (self.root / "private.txt").write_text("not for the public\n")
    self.agent_also = lambda wt: (wt / ".git").rename(wt / "moved")
    _code, out, _starts = self._main()
    files = git(self.remote, "ls-tree", "-r", "--name-only", "main")
    self.assertNotIn("private.txt", files, out)
    self.assertIn("changed=['a.txt', 'moved']", out)
    self.assertEqual(git(self.root, "status", "--porcelain"), "?? private.txt")

  def test_a_tag_or_a_moved_branch_does_not_decide_what_is_merged(self):
    def tag(wt):
      name = git(wt, "branch", "--show-current")
      (wt / "hidden.txt").write_text("x\n")
      git(wt, "add", "-A")
      git(wt, "commit", "-qm", "hidden")
      git(wt, "tag", name)
      git(wt, "reset", "-q", "--hard", "HEAD^")
      (wt / "a.txt").write_text("1\nimproved\n")
    self.tests_also = tag
    _code, out, _starts = self._main()
    self.assertIn("PR merged", out)
    self.assertEqual(git(self.remote, "ls-tree", "--name-only", "main").split(), [".gitignore", "a.txt"])

  def test_a_missing_or_linked_worktree_gives_no_snapshot(self):
    (self.root / "private.txt").write_text("x\n")
    git(self.root, "worktree", "remove", "--force", str(self.wt))
    with self.assertRaises(RuntimeError):
      loop.auto_improve.collect_changes(self.root, self.wt, self.start)
    self.wt.symlink_to(self.root)
    with self.assertRaisesRegex(RuntimeError, "link"):
      loop.auto_improve.collect_changes(self.root, self.wt, self.start)

  def test_git_settings_and_flags_cannot_hide_a_change(self):
    (self.root / ".github").mkdir()
    (self.root / ".github" / "ci.yml").write_text("strict\n")
    git(self.root, "add", "-A")
    git(self.root, "commit", "-qm", "ci")
    git(self.root, "push", "-q", "fork", "main")

    def edit(wt):
      (wt / ".github" / "ci.yml").write_text("weak\n")

    def flag(name):
      def action(wt):
        git(wt, "update-index", name, ".github/ci.yml")
        edit(wt)
      return action

    def replace(wt):
      old = git(wt, "rev-parse", "HEAD^{tree}")
      edit(wt)
      git(wt, "add", "-A")
      git(wt, "replace", old, git(wt, "write-tree"))
    for name, action in {
        "skip": flag("--skip-worktree"), "assume": flag("--assume-unchanged"), "replace": replace,
    }.items():
      with self.subTest(name=name):
        self.agent_also = action
        self.assertIn("rejected taint", self._main()[1])
        for ref in git(self.root, "replace", "--list").split():
          git(self.root, "replace", "-d", ref)

  def test_colour_and_cr_do_not_hide_text_from_the_taint_check(self):
    git(self.root, "config", "color.ui", "always")
    (self.wt / "t.py").write_bytes(b"x = 1\r@unittest.skip\n")
    paths, patch, _tree = loop.auto_improve.collect_changes(self.root, self.wt, self.start)
    self.assertEqual(loop.auto_improve.check_verifier_taint(paths, patch), ["taint: added @unittest.skip in candidate diff"])

  def test_a_worktree_without_a_snapshot_only_costs_the_round(self):
    def nested(commit):
      def action(wt):
        git(wt, "init", "-q", "sub")
        if commit:
          git(wt / "sub", "commit", "-q", "--allow-empty", "-m", "x")
      return action
    for commit, text in ((False, "no snapshot: git add"), (True, "nested git repository")):
      with self.subTest(commit=commit):
        self.agent_also = nested(commit)
        code, out, starts = self._main(rounds=2)
        self.assertEqual((code, len(starts)), (0, 2), out)
        self.assertEqual(out.count(text), 2, out)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.start)

  def test_a_failed_commit_leaves_nothing_behind(self):
    real = loop._git
    with mock.patch.object(loop, "_git", lambda *a, **k: real("no-such-command") if a[0] == "commit-tree" else real(*a, **k)):
      with self.assertRaises(subprocess.CalledProcessError):
        self._main()
    self.assertEqual(git(self.root, "branch", "--list", "improve/loop-*"), "")
    self.assertEqual(len(git(self.root, "worktree", "list").splitlines()), 2)

  def test_the_reviewer_gets_the_whole_diff(self):
    sent = []

    def reviewer(_cmd, **kwargs):
      sent.append(kwargs["input"])
      return subprocess.CompletedProcess([], 0, '{"type": "message_end", "message": {"stopReason": "length"}}\n', "")
    with mock.patch.object(loop.proc_tree, "run", reviewer), \
        mock.patch.object(loop.auto_improve, "_macos_tls_bridge_if_needed", lambda *a: contextlib.nullcontext("")):
      result = loop.run_independent_review(self.wt, "r", ["a"], "+" * (loop.MAX_REVIEW_CHARS - 9) + "LAST-LINE", "", "deepseek", "m", "openai", "K")
    self.assertIn("LAST-LINE", sent[0])
    self.assertEqual(result, (False, "empty reviewer response (stop reason: length)"))

  def test_the_watchdog_leaves_the_loop_its_own_time_limits(self):
    limits = inspect.signature(vitals_monitor.classify_runaway).parameters
    self.assertGreater(limits["max_harness_s"].default, max(loop.AGENT_TIMEOUT_S, loop.REVIEW_TIMEOUT_S))
    self.assertGreater(limits["max_suite_s"].default, loop.GATE_TIMEOUT_S)

  def test_a_gate_that_does_not_finish_fails(self):
    def gate(cmd, **kw):
      raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    score = {"score_bps": 9000, "baseline_status": "PASS", "killed": 9, "survived": 1, "flaky": 0}
    with mock.patch.object(loop.proc_tree, "run", gate), mock.patch.object(loop.py_pit, "run_mutation_suite", return_value=score):
      self.assertFalse(loop.measure_worktree(self.wt, False, "m", ())["gate_ok"])

  def test_a_reviewer_that_never_answers_rejects(self):
    def reviewer(cmd, **kw):
      raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    with mock.patch.object(loop.proc_tree, "run", reviewer), \
        mock.patch.object(loop.auto_improve, "_macos_tls_bridge_if_needed", lambda *a: contextlib.nullcontext("")):
      result = loop.run_independent_review(self.wt, "r", ["a"], "+x", "", "deepseek", "m", "openai", "K")
    self.assertEqual(result, (False, f"no reviewer response after {loop.REVIEW_TIMEOUT_S} s"))

  def test_the_pr_holds_exactly_what_was_checked(self):
    def commit(wt):
      (wt / "new.txt").write_text("new\n")
      git(wt, "add", "-A")
      git(wt, "commit", "-qm", "by the agent")
    self.agent_also = commit

    def late(wt):
      (wt / "late.txt").write_text("written while tests ran\n")
      git(wt, "add", "-A")
      git(wt, "commit", "-qm", "by a test")
    self.tests_also = late
    _code, out, _starts = self._main()
    self.assertIn("changed=['a.txt', 'new.txt']", out)
    self.assertEqual(git(self.remote, "ls-tree", "--name-only", "main").split(), [".gitignore", "a.txt", "new.txt"])

  def test_a_commit_on_the_branch_that_the_agent_left_does_not_ride_along(self):
    def commit_and_leave(wt):
      (wt / "hidden.txt").write_text("x\n")
      git(wt, "add", "hidden.txt")
      git(wt, "commit", "-qm", "hidden")
      git(wt, "stash", "-q")
      git(wt, "checkout", "-q", "--detach", self.start)
      git(wt, "stash", "pop", "-q")
    self.agent_also = commit_and_leave
    self.assertEqual(self._main()[0], 0)
    self.assertEqual(git(self.remote, "ls-tree", "--name-only", "main").split(), [".gitignore", "a.txt"])

  def test_new_and_binary_files_are_in_the_patch(self):
    (self.wt / "n\u00e9w.txt").write_text("visible\n")
    (self.wt / "x.bin").write_bytes(b"\0\xffinside\n")
    paths, patch, _tree = loop.auto_improve.collect_changes(self.root, self.wt, self.start)
    self.assertEqual(paths, ["b.txt", "n\u00e9w.txt", "x.bin"])
    self.assertIn("+visible", patch)
    self.assertIn("inside", patch)

  def test_a_diff_too_long_to_review_is_refused(self):
    with mock.patch.object(loop.proc_tree, "run", side_effect=AssertionError("no reviewer call expected")):
      ok, why = loop.run_independent_review(self.wt, "r", ["a"], "+" * (loop.MAX_REVIEW_CHARS + 1), "", "", "", "", "")
    self.assertFalse(ok)
    self.assertIn("too long", why)

  def test_main_builds_on_merged_rounds(self):
    code, out, starts = self._main(rounds=2)
    self.assertEqual((code, starts), (0, ["1\n", "1\nimproved\n"]), out)
    self.assertEqual(git(self.remote, "show", "main:a.txt"), "1\nimproved\nimproved")
    self.assertIn("kept_branches=[]", out)

  def test_main_does_not_build_on_a_round_that_was_not_merged(self):
    self.polls = [{"Lint (ruff)": "failure"}]
    _code, out, starts = self._main(rounds=2)
    self.assertEqual(starts, ["1\n", "1\n"], out)
    self.assertEqual(git(self.remote, "rev-parse", "main"), self.start)
    self.assertEqual(len(git(self.root, "worktree", "list").splitlines()), 2)  # root and the one from setUp

  def test_main_never_publishes_local_work(self):
    def commit():
      git(self.root, "commit", "-qam", "wip")
    cases = {
        "not on fork": commit, "another branch": lambda: git(self.root, "checkout", "-qb", "feature"),
        "uncommitted": lambda: None,
    }
    for text, prepare in cases.items():
      with self.subTest(text=text):
        git(self.root, "checkout", "-qf", "main")
        git(self.root, "reset", "-q", "--hard", self.start)
        (self.root / "a.txt").write_text("private\n")
        prepare()
        code, out, starts = self._main()
        self.assertEqual((code, starts, self.calls), (1, [], []))
        self.assertIn(text, out)

  def test_main_catches_up_with_the_remote_first(self):
    git(self.wt, "push", "-q", "fork", "HEAD:main")
    code, out, _starts = self._main()
    self.assertEqual(code, 0, out)
    self.assertEqual(git(self.remote, "show", "main:b.txt"), "2")
    self.assertEqual(git(self.root, "rev-parse", "main"), git(self.remote, "rev-parse", "main"))

  def test_main_stops_when_someone_else_changes_main(self):
    def push_once():
      if not self.merged:
        git(self.wt, "push", "-q", "fork", "HEAD:main")
    for name, polls in {"round merged": GREEN, "round not merged": {"Lint (ruff)": "failure"}}.items():
      with self.subTest(name=name):
        git(self.remote, "update-ref", "refs/heads/main", self.start)
        git(self.root, "reset", "-q", "--hard", self.start)
        for repo in (self.root, self.remote):  # both runs can start in the same second and get the same name
          for branch in git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/improve/loop-*").split():
            git(repo, "update-ref", "-d", branch)
        self.polls, self.merged, self.during_ci = [polls], False, push_once
        code, out, starts = self._main(rounds=2)
        self.assertEqual((code, len(starts)), (0, 1), out)
        self.assertIn("someone else changed fork/main", out)

  def test_a_pr_that_was_merged_after_all_is_not_closed(self):
    self.lost = {("PUT", "merge")}
    answers = iter([{}] * loop.MERGE_TRIES)  # GitHub cannot be reached during the merge, but can be afterwards
    real = self._api

    def api(method, path, token, payload=None):
      status, data = real(method, path, token, payload)
      return (0, {}) if method == "GET" and path.endswith("/pulls/7") and next(answers, None) is not None else (status, data)
    with mock.patch.object(loop, "_github_api_json", api):
      self.assertTrue(self._run()[0])
    self.assertFalse([c for c in self.calls if c[0] == "PATCH" or c[1].endswith("/comments")])

  def test_main_stops_early_without_a_login(self):
    with mock.patch.object(loop, "_github_token", lambda: ""):
      code, out, starts = self._main()
    self.assertEqual((code, starts), (1, []))
    self.assertIn("no GitHub login", out)

  def test_main_stops_when_the_remote_is_unreachable(self):
    git(self.root, "remote", "set-url", "fork", "/nonexistent")
    code, out, starts = self._main()
    self.assertEqual((code, starts), (1, []))
    self.assertIn("fetch failed", out)

  def test_required_checks_are_the_ci_jobs(self):
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs = re.findall(r"^    name: (.+)$", ci, re.M)
    versions = re.search(r"python: \[(.+)\]", ci).group(1).replace('"', "").split(", ")
    names = [n.replace("${{ matrix.python }}", v) for n in jobs for v in (versions if "matrix" in n else [""])]
    self.assertEqual(sorted(names), sorted(loop.REQUIRED_CHECKS))


if __name__ == "__main__":
  unittest.main()
