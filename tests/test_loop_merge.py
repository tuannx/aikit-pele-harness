# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""The improvement loop reaches main only through a PR with green CI. Uses local git repos, no network."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import pele_improve_loop as loop  # noqa: E402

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
    self.merge_status = 200
    self.during_ci = lambda: None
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
    self.calls.append((method, path.split("?")[0], payload))
    if path.endswith("/pulls"):
      return 201, {"number": 7, "html_url": "https://github.com/o/r/pull/7"}
    if "/check-runs" in path:
      self.assertIn(self.sha, path)
      self.during_ci()
      checks = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
      if isinstance(checks, Exception):
        raise checks
      return 200, {"check_runs": [{"name": n, "conclusion": c} for n, c in checks.items()]}
    if path.endswith("/merge"):
      if self.merge_status == 200:
        git(self.remote, "update-ref", "refs/heads/main", payload["sha"])
      return self.merge_status, {"message": "rule"}
    return 200, {}

  def _run(self):
    return loop._pr_and_merge_to_main("improve/x", self.wt, "fork", "o/r", "title", "body")

  def _assert_not_merged(self, result, text):
    self.assertEqual(result[0], False)
    self.assertIn(text, result[3])
    self.assertEqual(git(self.remote, "rev-parse", "main"), self.start)
    self.assertEqual(git(self.root, "rev-parse", "main"), self.start)
    self.assertEqual(git(self.root, "rev-parse", "improve/x"), self.sha)

  def _assert_closed(self):
    self.assertIn(("PATCH", "/repos/o/r/pulls/7", {"state": "closed"}), self.calls)

  def test_waits_for_every_check_then_merges_what_was_checked(self):
    pending = {**GREEN, "Lint (ruff)": None}
    self.polls = [{}, OSError("offline"), {"Lint (ruff)": "success"}, pending, GREEN]
    merged, pushed, url, _note = self._run()
    self.assertEqual((merged, pushed, url), (True, True, "https://github.com/o/r/pull/7"))
    self.assertEqual(sum("/check-runs" in c[1] for c in self.calls), 5)
    self.assertEqual([c[2]["sha"] for c in self.calls if c[1].endswith("/merge")], [self.sha])
    self.assertEqual(git(self.root, "rev-parse", "main"), self.sha)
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
    self.merge_status = 405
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
    self.assertEqual(git(self.root, "rev-parse", "main"), self.sha)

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
    self.assertEqual(git(self.root, "rev-parse", "fork/main"), self.sha)

  def test_required_checks_are_the_ci_jobs(self):
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs = re.findall(r"^    name: (.+)$", ci, re.M)
    versions = re.search(r"python: \[(.+)\]", ci).group(1).replace('"', "").split(", ")
    names = [n.replace("${{ matrix.python }}", v) for n in jobs for v in (versions if "matrix" in n else [""])]
    self.assertEqual(sorted(names), sorted(loop.REQUIRED_CHECKS))


if __name__ == "__main__":
  unittest.main()
