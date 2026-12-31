# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""The maintainer report must show the verified 8-task goal, not the stale 6-task one."""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
# PATH="" keeps the import side-effect free: no gh CLI, no network, no machine state on disk.
with mock.patch.dict(os.environ, {"PATH": ""}):
    try:
        import maintainer_status  # noqa: E402
    except SystemExit as _exc:  # a mutated __main__ guard runs the report on import
        raise AssertionError(f"importing tools/maintainer_status.py exited: {_exc!r}") from _exc


class MaintainerStatusTests(unittest.TestCase):

    def test_goal_matches_the_verified_eight_task_summary(self):
        with open(os.path.join(ROOT, "maintainer", "goal.json")) as fh:
            goal = json.load(fh)
        with open(os.path.join(ROOT, "results", "summary.json")) as fh:
            summary = json.load(fh)
        agg = summary["aggregates"]["eight_tasks_n1"]
        m = goal["metrics"]["eight_task_average"]
        self.assertEqual(m["n_tasks"], 8)
        self.assertEqual(m["baseline_arm"], round(agg["baseline_mean"], 3))
        self.assertEqual(m["current_harness"], round(agg["harness_mean"], 3))
        self.assertEqual(m["target"], round(agg["baseline_mean"] + m["target_min_gain"], 3))
        self.assertEqual(goal["metrics"]["cost_proxy_vs_baseline"]["current_delta_pct"],
                         agg["cost_proxy_delta_pct"])
        self.assertNotIn("six_task_average", goal["metrics"])

    def test_report_prints_eight_task_numbers_and_checkpoint_status(self):
        with mock.patch.object(maintainer_status, "gh", return_value=None):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = maintainer_status.main()
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("Eight-task average", out)
        self.assertIn("0.312", out)
        self.assertIn("0.326", out)
        self.assertIn("0.362", out)
        self.assertNotIn("six-task", out.lower())
        self.assertIn("2027-01-05", out)
        self.assertIn("status: missed", out)

    # --- deterministic mutant-kill table -------------------------------------

    @staticmethod
    def _run_report(gh=None):
        kw = {"side_effect": gh} if callable(gh) else {"return_value": gh}
        with mock.patch.object(maintainer_status, "gh", **kw):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = maintainer_status.main()
        return rc, buf.getvalue()

    def test_gh_subprocess_contract_and_return_table(self):
        class _Proc:
            def __init__(self, stdout, returncode):
                self.stdout, self.returncode = stdout, returncode

        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw))
            return _Proc('{"ok": 1}', 0)

        with mock.patch.object(maintainer_status.subprocess, "run", fake_run):
            self.assertEqual(maintainer_status.gh("run", "list"), {"ok": 1})
        self.assertEqual(calls[0][0], ["gh", "run", "list"])
        self.assertEqual(calls[0][1],
                         {"capture_output": True, "text": True, "timeout": 60})

        # returncode != 0 must yield None even when stdout is non-empty (kills And->Or)
        cases = [((0, '{"a": 1}'), {"a": 1}), ((0, "   "), None),
                 ((1, "123"), None), ((1, '{"a": 1}'), None), ((0, '{"b": 2}'), {"b": 2})]
        for (rc_, stdout), expected in cases:
            with mock.patch.object(maintainer_status.subprocess, "run",
                                   return_value=_Proc(stdout, rc_)):
                self.assertEqual(maintainer_status.gh("issue", "list"), expected,
                                 f"returncode={rc_} stdout={stdout!r}")

    def test_days_left_divides_by_86400(self):
        now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        cases = [("2026-01-03T00:00:00+00:00", 2.0),
                 ("2026-01-01T06:00:00+00:00", 0.25),
                 ("2026-01-01T00:00:00+00:00", 0.0),
                 ("2025-12-31T00:00:00+00:00", -1.0)]
        for at, expected in cases:
            self.assertAlmostEqual(maintainer_status.days_left(at, now), expected,
                                   places=6, msg=at)

    def test_gain_needed_is_target_minus_harness(self):
        with open(os.path.join(ROOT, "maintainer", "goal.json")) as fh:
            m = json.load(fh)["metrics"]["eight_task_average"]
        diff = f"gain needed {m['target'] - m['current_harness']:+.3f}"
        summed = f"gain needed {m['target'] + m['current_harness']:+.3f}"
        rc, out = self._run_report(None)
        self.assertEqual(rc, 0)
        self.assertIn(diff, out)
        self.assertNotIn(summed, out)

    def test_hard_date_flag_boundary_table(self):
        cases = [(0.0, "(0.0 days left)"), (1.5, "(1.5 days left)"), (-0.5, "(PASSED)")]
        for left, expected in cases:
            with mock.patch.object(maintainer_status, "days_left", return_value=left):
                rc, out = self._run_report(None)
            self.assertEqual(rc, 0)
            self.assertIn(expected, out, f"days_left={left}")
            if left == 0.0:
                self.assertNotIn("(PASSED)", out)

    def test_latest_ci_run_uses_the_first_entry_only(self):
        runs = [{"status": "completed", "conclusion": "success",
                 "url": "https://x/run/one", "headSha": "aaaaaaa1111"},
                {"status": "completed", "conclusion": "failure",
                 "url": "https://x/run/two", "headSha": "bbbbbbb2222"}]

        def fake_gh(*args):
            return runs if args[0] == "run" else []

        rc, out = self._run_report(fake_gh)
        self.assertEqual(rc, 0)
        self.assertIn("at aaaaaaa https://x/run/one", out)
        self.assertIn("completed/success", out)
        self.assertNotIn("bbbbbbb", out)
        self.assertNotIn("run/two", out)
        self.assertNotIn("Main is red", out)

    # --- open issue/PR tag table: kills age Sub->Add, negate_drop, GtE->Gt ---

    @staticmethod
    def _frozen_now(at):
        real_dt = dt.datetime

        class _Frozen(real_dt):
            @classmethod
            def now(cls, tz=None):
                return at.astimezone(tz) if tz else at

        return mock.patch.object(maintainer_status, "dt",
                                 types.SimpleNamespace(datetime=_Frozen, timezone=dt.timezone))

    def test_open_item_tags_table(self):
        now = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.timezone.utc)
        # (labels, updatedAt, expected trailing tags, forbidden substrings)
        cases = [
            (["bug"], "2026-05-26T12:00:00Z", "", ["needs-label", "stale"]),          # age 6d: not stale
            ([], "2026-05-26T12:00:00Z", "needs-label", ["stale"]),                  # empty labels tagged
            (["bug"], "2026-05-25T12:00:00Z", "stale 7d", ["needs-label"]),          # age == 7d is stale
            ([], "2026-05-24T12:00:00Z", "needs-label stale 8d", []),                # age 8d, both tags
        ]
        for labels, updated, wanted, forbidden in cases:
            item = {"number": 7, "title": "t", "updatedAt": updated,
                    "labels": [{"name": n} for n in labels], "author": {"login": "alice"}}

            def fake_gh(*args, _item=item):
                return [_item] if args[0] in ("issue", "pr") else []

            with self._frozen_now(now):
                rc, out = self._run_report(fake_gh)
            self.assertEqual(rc, 0)
            item_lines = [ln for ln in out.splitlines() if ln.startswith("- #7 ")]
            self.assertEqual(len(item_lines), 2, f"labels={labels} updatedAt={updated}")
            tail = " ".join(f"(alice) {wanted}".split())
            for ln in item_lines:
                self.assertTrue(" ".join(ln.split()).endswith(tail),
                                f"labels={labels} updatedAt={updated}: {ln!r} !~ {tail!r}")
                for tok in forbidden:
                    self.assertNotIn(tok, ln, f"labels={labels} updatedAt={updated}: {ln!r}")

    # --- __main__ guard: kills the module-level Eq->NotEq mutant --------------

    def test_script_entrypoint_runs_report_and_import_does_not(self):
        script = os.path.join(ROOT, "tools", "maintainer_status.py")
        env = dict(os.environ, PATH="")  # gh absent -> offline, deterministic report
        proc = subprocess.run([sys.executable, script], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Eight-task average", proc.stdout)

        # importing the module must never execute the report
        spec = importlib.util.spec_from_file_location("maintainer_status_import_probe", script)
        probe = importlib.util.module_from_spec(spec)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": ""}):  # no gh CLI even if the guard misfires
            with contextlib.redirect_stdout(buf):
                spec.loader.exec_module(probe)
        self.assertEqual(buf.getvalue(), "")
        self.assertTrue(callable(probe.main))


if __name__ == "__main__":
    unittest.main()
