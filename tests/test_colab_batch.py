# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline tests for the zero-tunnel ephemeral Colab batch runner."""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import colab_batch  # noqa: E402


class ColabBatchTests(unittest.TestCase):

    def test_parse_arms_and_trial_plan(self):
        self.assertEqual(colab_batch.parse_arms("b0,v1,b0"), ["b0", "v1"])
        self.assertEqual(colab_batch.parse_arms(["v1"]), ["v1"])
        with self.assertRaises(ValueError):
            colab_batch.parse_arms("nope")
        self.assertEqual(colab_batch.trial_plan(["b0", "v1"], 2), [
            {"arm": "b0", "repeat": 1}, {"arm": "v1", "repeat": 1},
            {"arm": "b0", "repeat": 2}, {"arm": "v1", "repeat": 2},
        ])
        with self.assertRaises(ValueError):
            colab_batch.trial_plan(["b0"], 0)

    def test_default_model_is_gemini_helium_and_cost_proxy_uses_its_rates(self):
        self.assertEqual(colab_batch.DEFAULT_MODEL, "gemini-helium")
        self.assertEqual(
            colab_batch.cost_proxy({"input": 1_000_000, "cached": 0, "output": 1_000_000}),
            9.0)
        self.assertEqual(
            colab_batch.cost_proxy({"input": 1_000_000, "cached": 1_000_000, "output": 0}),
            0.075)

    def test_cost_proxy_rejects_bad_tokens_or_unknown_model(self):
        # guards `if not isinstance(tokens, dict) or price is None: return None`
        self.assertIsNone(colab_batch.cost_proxy({"input": 10}, "no-such-model"))
        self.assertIsNone(colab_batch.cost_proxy("not-a-dict"))
        self.assertIsNone(colab_batch.cost_proxy(None, "gemini-helium"))
        self.assertIsNone(colab_batch.cost_proxy({"input": "abc"}))

    def test_cost_proxy_missing_and_zero_token_keys_contribute_nothing(self):
        # every token bucket defaults to 0 (not 1) when absent or exactly zero
        self.assertEqual(colab_batch.cost_proxy({"output": 1_000_000}), 7.5)
        self.assertEqual(
            colab_batch.cost_proxy({"input": 0, "output": 1_000_000}), 7.5)
        self.assertEqual(colab_batch.cost_proxy({"input": 1_000_000}), 1.5)
        self.assertEqual(
            colab_batch.cost_proxy({"input": 1_000_000, "output": 0}), 1.5)
        self.assertEqual(colab_batch.cost_proxy({"input": 2_000_000}), 3.0)
        self.assertEqual(
            colab_batch.cost_proxy({"input": 2_000_000, "cached": 0}), 3.0)
        self.assertEqual(colab_batch.cost_proxy({}), 0.0)

    def test_summarize_token_totals_start_at_zero_without_token_dicts(self):
        rows = [{"arm": "b0", "score": 0.5, "wall_s": 2.0},
                {"arm": "b0", "score": None, "wall_s": None}]
        summary = colab_batch.summarize(rows)
        b0 = summary["per_arm"]["b0"]
        self.assertEqual(b0["total_tokens"],
                         {"input": 0, "cached": 0, "output": 0, "calls": 0})
        self.assertEqual(b0["n"], 2)
        self.assertEqual(b0["n_scored"], 1)
        self.assertEqual(b0["mean_score"], 0.5)
        self.assertIsNone(b0["cost_proxy_usd"])
        self.assertNotIn("delta_v1_minus_b0", summary)

    def test_summarize_mean_delta_errors_and_cost_proxy(self):
        rows = [
            {"arm": "b0", "score": 0.2, "tokens": {"input": 1000, "cached": 0, "output": 100, "calls": 2}, "wall_s": 10.0},
            {"arm": "b0", "score": 0.4, "tokens": {"input": 1000, "cached": 1000, "output": 100, "calls": 2}, "wall_s": 20.0},
            {"arm": "v1", "score": 0.5, "tokens": {"input": 1000, "cached": 0, "output": 100, "calls": 3}, "wall_s": 5.5, "error": "smoke"},
        ]
        for row in rows:
            row["cost_proxy_usd"] = colab_batch.cost_proxy(row["tokens"])
        summary = colab_batch.summarize(rows)
        b0, v1 = summary["per_arm"]["b0"], summary["per_arm"]["v1"]
        self.assertEqual((b0["n"], b0["n_scored"], b0["mean_score"]), (2, 2, 0.3))
        self.assertEqual(b0["total_tokens"]["calls"], 4)
        self.assertEqual(b0["errors"], 0)
        self.assertEqual(v1["errors"], 1)
        self.assertEqual(summary["delta_v1_minus_b0"], 0.2)
        self.assertIn("not money spent", summary["cost_proxy_note"])

    def test_summarize_partial_token_dicts_and_wall_rounding(self):
        # guards `int(tok.get(key, 0) or 0)`: missing/zero buckets add 0, not 1
        # guards mean_wall_s: sum/len (not sum*len) rounded to exactly 1 decimal
        rows = [
            {"arm": "b0", "score": 0.25, "tokens": {"input": 7}, "wall_s": 1.24},
            {"arm": "b0", "score": 0.75, "tokens": {"input": 0, "output": 3}, "wall_s": 1.24},
        ]
        summary = colab_batch.summarize(rows)
        b0 = summary["per_arm"]["b0"]
        self.assertEqual(b0["total_tokens"],
                         {"input": 7, "cached": 0, "output": 3, "calls": 0})
        # (1.24 + 1.24) / 2 = 1.24 -> 1.2 (division, one decimal)
        self.assertEqual(b0["mean_wall_s"], 1.2)

    def test_run_one_trial_streams_with_flush_and_exact_timeout_and_wall(self):
        # guards the flushed progress print, timeout = timeout_min*60 + 180,
        # and wall_s = round(later_monotonic - started, 1)
        printed = []

        def fake_print(*args, **kwargs):
            printed.append((args, kwargs))

        with tempfile.TemporaryDirectory() as d:
            out_dir = Path(d)
            out_dir.joinpath("b0-r1.json").write_text(json.dumps({
                "tokens": {"input": 10, "cached": 0, "output": 5, "calls": 1},
                "grade": {"score": 1.0},
                "verify": False,
            }))
            args = argparse.Namespace(
                task="tasks/beam-mini", model="gemini-helium", max_calls=3,
                timeout_min=2.5, min_interval=0.0, base_url=None)
            with mock.patch.object(
                    colab_batch, "_stream_trial", return_value=(0, False)) as stream, \
                    mock.patch.object(colab_batch.time, "monotonic",
                                      side_effect=[100.0, 112.5]), \
                    mock.patch("builtins.print", side_effect=fake_print):
                row = colab_batch._run_one_trial(
                    args, {"arm": "b0", "repeat": 1}, 1, 2, out_dir, {})
        self.assertEqual(stream.call_args.args[4], 330)  # 2.5*60 + 180, not 2.5*60 - 180
        self.assertEqual(stream.call_args.kwargs["prefix"], "[b0 r1] ")
        self.assertEqual(row["wall_s"], 12.5)
        self.assertEqual(row["score"], 1.0)
        self.assertEqual(printed, [(
            (f"[batch] trial 1/2: arm=b0 repeat=1 -> {out_dir / 'b0-r1.json'}",),
            {"flush": True})])

    def test_plan_command_lists_every_trial(self):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(buf):
            rc = colab_batch.main(["plan", "--arms", "b0,v1", "--repeats", "2"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("trial "), 4)
        self.assertIn("arm=b0 repeat=2", out)
        self.assertIn("arm=v1 repeat=1", out)
        self.assertIn("model=gemini-helium", out)

    def test_run_with_a_local_fake_model_writes_the_grid(self):
        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                out = {"id": "x", "object": "chat.completion", "created": 0,
                       "model": body.get("model", "m"),
                       "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done."},
                                     "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                    os.environ, {"GEMINI_API_KEY": "not-a-real-key"}):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = colab_batch.main([
                        "run", "--arms", "b0,v1", "--repeats", "1",
                        "--out-dir", d, "--max-calls", "2", "--min-interval", "0",
                        "--timeout-min", "5", "--base-url",
                        f"http://127.0.0.1:{srv.server_port}/v1", "--model", "gemini-helium",
                    ])
                self.assertEqual(rc, 0, buf.getvalue()[-2000:])
                with open(os.path.join(d, "colab-grid.json")) as fh:
                    grid = json.load(fh)
                self.assertEqual([row["arm"] for row in grid["rows"]], ["b0", "v1"])
                self.assertEqual([row["verify"] for row in grid["rows"]], [False, True])
                self.assertTrue(all(row["error"] is None for row in grid["rows"]))
                self.assertIsInstance(grid["rows"][0]["score"], float)
                self.assertEqual(grid["summary"]["per_arm"]["b0"]["n"], 1)
                self.assertEqual(grid["summary"]["per_arm"]["v1"]["n"], 1)
                self.assertIn("delta_v1_minus_b0", grid["summary"])
                self.assertTrue(all(row.get("cost_proxy_usd") is not None for row in grid["rows"]))
                self.assertEqual(len(os.listdir(d)), 5)  # 2 results, 2 logs, 1 grid
        finally:
            srv.shutdown()
            srv.server_close()

    def test_summarize_mean_wall_s_counts_a_missing_wall_s_as_zero(self):
        # guards `sum(row.get("wall_s") or 0 ...)`: a row without wall_s adds
        # 0.0 seconds to the arm mean, not 1.0 (mean 1.0, not 1.5)
        rows = [{"arm": "b0", "score": 1.0, "wall_s": 2.0},
                {"arm": "b0", "score": 0.0}]
        b0 = colab_batch.summarize(rows)["per_arm"]["b0"]
        self.assertEqual(b0["n"], 2)
        self.assertEqual(b0["mean_wall_s"], 1.0)

    def test_run_one_trial_keeps_its_own_error_and_copies_a_result_error(self):
        # guards `error = error or str(result["error"])[:500]`: a result-level
        # error is copied when nothing else failed, and an existing error
        # (timeout / unreadable JSON) is never overwritten by it
        args = argparse.Namespace(
            task="tasks/beam-mini", model="gemini-helium", max_calls=3,
            timeout_min=1.0, min_interval=0.0, base_url=None)
        with tempfile.TemporaryDirectory() as d:
            out_dir = Path(d)
            out_dir.joinpath("b0-r1.json").write_text(json.dumps({
                "error": "boom",
                "tokens": {"input": 1, "cached": 0, "output": 1, "calls": 1},
                "grade": {"score": 0.0}}))
            with mock.patch.object(
                    colab_batch, "_stream_trial", return_value=(0, False)), \
                    mock.patch.object(colab_batch.time, "monotonic",
                                      side_effect=[10.0, 11.0]), \
                    contextlib.redirect_stdout(io.StringIO()):
                row = colab_batch._run_one_trial(
                    args, {"arm": "b0", "repeat": 1}, 1, 1, out_dir, {})
            self.assertEqual(row["error"], "boom")
            with mock.patch.object(
                    colab_batch, "_stream_trial", return_value=(-9, True)), \
                    mock.patch.object(colab_batch.time, "monotonic",
                                      side_effect=[10.0, 11.0]), \
                    contextlib.redirect_stdout(io.StringIO()):
                timed_out = colab_batch._run_one_trial(
                    args, {"arm": "b0", "repeat": 1}, 1, 1, out_dir, {})
        self.assertEqual(timed_out["error"], "trial timeout after 1.0s")

    def test_stream_trial_merges_output_flushes_lines_and_arms_a_daemon_timer(self):
        # guards Popen(bufsize=1, stderr=STDOUT, text=True), the per-line
        # `print(..., end="", flush=True)` echo, and `timer.daemon = True`
        # plus timer.start()/timer.cancel() around the stream
        proc = mock.Mock()
        proc.stdout = iter(["line one\n", "line two\n"])
        proc.wait.return_value = 0
        timers = []

        class FakeTimer:

            def __init__(self, interval, fn):
                self.interval = interval
                self.fn = fn
                self.daemon = False  # threading.Timer default: non-daemon
                self.started = False
                self.cancelled = False
                timers.append(self)

            def start(self):
                self.started = True

            def cancel(self):
                self.cancelled = True

        printed = []
        with tempfile.TemporaryDirectory() as d:
            log_path = Path(d) / "b0-r1.log"
            with mock.patch.object(colab_batch.subprocess, "Popen",
                                   return_value=proc) as popen, \
                    mock.patch.object(colab_batch.threading, "Timer", FakeTimer), \
                    mock.patch("builtins.print",
                               side_effect=lambda *a, **k: printed.append((a, k))):
                rc, killed = colab_batch._stream_trial(
                    ["python", "-c", "pass"], d, {"X": "1"}, log_path, 7.5,
                    prefix="[b0 r1] ")
            log_text = log_path.read_text()
        self.assertEqual((rc, killed), (0, False))
        kwargs = popen.call_args.kwargs
        self.assertEqual(kwargs["bufsize"], 1)
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertIs(kwargs["text"], True)
        self.assertEqual(log_text, "line one\nline two\n")
        self.assertEqual([p[0] for p in printed],
                         [("[b0 r1] line one\n",), ("[b0 r1] line two\n",)])
        self.assertTrue(all(p[1]["end"] == "" and p[1]["flush"] is True
                            for p in printed))
        self.assertEqual(len(timers), 1)
        self.assertEqual(timers[0].interval, 7.5)
        self.assertIs(timers[0].daemon, True)
        self.assertTrue(timers[0].started)
        self.assertTrue(timers[0].cancelled)

    def test_stream_trial_timeout_kills_the_child_and_reports_killed(self):
        # guards `killed = True` in on_timeout(): a fired timer reports the
        # trial as killed and terminates the subprocess
        proc = mock.Mock()
        proc.stdout = iter([])
        proc.wait.return_value = -9

        class FiringTimer:

            def __init__(self, interval, fn):
                self.interval = interval
                self.fn = fn
                self.daemon = False

            def start(self):  # fires at once, like a real timeout
                self.fn()

            def cancel(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            log_path = Path(d) / "b0-r1.log"
            with mock.patch.object(colab_batch.subprocess, "Popen",
                                   return_value=proc), \
                    mock.patch.object(colab_batch.threading, "Timer",
                                      FiringTimer), \
                    mock.patch("builtins.print"):
                rc, killed = colab_batch._stream_trial(
                    ["python", "-c", "pass"], d, {}, log_path, 0.01,
                    prefix="[b0 r1] ")
        self.assertEqual(rc, -9)
        self.assertIs(killed, True)
        proc.kill.assert_called_once_with()

    def test_print_summary_flushes_and_prints_delta_only_when_present(self):
        # guards `print(..., flush=True)` on both lines and the
        # `if "delta_v1_minus_b0" in summary` guard
        arm = {"n": 2, "n_scored": 2, "mean_score": 0.5, "errors": 1,
               "total_tokens": {"input": 0, "cached": 0, "output": 0, "calls": 3},
               "mean_wall_s": 4.5, "cost_proxy_usd": 0.25}
        printed = []
        with mock.patch("builtins.print",
                        side_effect=lambda *a, **k: printed.append((a, k))):
            colab_batch._print_summary({"per_arm": {"b0": arm},
                                        "delta_v1_minus_b0": 0.125})
            colab_batch._print_summary({"per_arm": {"b0": arm}})
        arm_line = ("[batch] b0: n=2 scored=2 mean_score=0.5 errors=1 "
                    "total_calls=3 mean_wall_s=4.5 cost_proxy_usd=0.25")
        delta_line = "[batch] delta v1 - b0 = +0.125000"
        self.assertEqual([p[0] for p in printed],
                         [(arm_line,), (delta_line,), (arm_line,)])
        self.assertTrue(all(p[1]["flush"] is True for p in printed))

    def test_run_grid_dry_run_numbers_trials_from_one_and_labels_verify_arm(self):
        # guards `enumerate(trials, 1)` (1-based, not 0) and
        # `trial["arm"] == "b0"` (b0 -> verify off, v1 -> verify on)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), \
                contextlib.redirect_stdout(buf):
            rc = colab_batch.main(["run", "--dry-run", "--arms", "b0,v1", "--repeats", "1"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("trial 1/2: arm=b0 repeat=1 verify=off (baseline)", out)
        self.assertIn("trial 2/2: arm=v1 repeat=1 verify=on (harness)", out)
        self.assertNotIn("trial 0/", out)

    def test_run_grid_creates_nested_out_dir_and_resolves_commit(self):
        # guards `out_dir.mkdir(parents=True, exist_ok=True)`:
        #   parents=True on a missing nested dir and exist_ok=True on an
        #   already-existing one; plus the commit chain
        #   `commit = args.commit or os.environ.get("PELE_COMMIT")`,
        #   `if not commit:` (git only when still unset),
        #   `capture_output=True, text=True` and
        #   `commit = ... if done.returncode == 0 else None`
        row = {"arm": "b0", "score": 1.0, "wall_s": 1.0, "error": None}
        git_ok = subprocess.CompletedProcess(["git"], 0, "deadbeef\n", "")
        git_bad = subprocess.CompletedProcess(["git"], 1, "", "not a repo")

        def run_once(out_dir, commit, env_extra, git_result):
            args = argparse.Namespace(
                arms="b0", repeats=1, dry_run=False, task="tasks/beam-mini",
                model="gemini-helium", max_calls=3, out_dir=str(out_dir),
                json_out=None, verify_extra=6, commit=commit, min_interval=0.0,
                timeout_min=1.0)
            env = {"GEMINI_API_KEY": "not-a-real-key", **env_extra}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(colab_batch, "_run_one_trial", return_value=row), \
                    mock.patch.object(colab_batch.subprocess, "run",
                                      return_value=git_result) as git, \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = colab_batch.run_grid(args)
            self.assertEqual(rc, 0)
            grid = json.loads((Path(out_dir) / "colab-grid.json").read_text())
            return grid["harness_commit"], git

        with tempfile.TemporaryDirectory() as d:
            nested = Path(d) / "deep" / "nested" / "out"
            self.assertFalse(nested.exists())
            # missing nested dir -> needs parents=True; explicit --commit wins
            # over git and git is never consulted
            got, git = run_once(nested, "explicit-sha", {}, git_ok)
            self.assertEqual(got, "explicit-sha")
            self.assertFalse(git.called)
            # same dir again -> needs exist_ok=True
            got, _ = run_once(nested, "explicit-sha", {}, git_ok)
            self.assertEqual(got, "explicit-sha")
            # no --commit: PELE_COMMIT is used verbatim, git still not called
            got, git = run_once(nested, None, {"PELE_COMMIT": "env-sha"}, git_ok)
            self.assertEqual(got, "env-sha")
            self.assertFalse(git.called)
            # nothing set: git rev-parse runs with text/captured output
            got, git = run_once(nested, None, {}, git_ok)
            self.assertEqual(got, "deadbeef")
            self.assertTrue(git.called)
            cmd = git.call_args.args[0]
            self.assertEqual(cmd[:4], ["git", "-C", str(colab_batch.ROOT), "rev-parse"])
            kwargs = git.call_args.kwargs
            self.assertIs(kwargs["capture_output"], True)
            self.assertIs(kwargs["text"], True)
            # a failing git rev-parse records no commit rather than its stdout
            got, _ = run_once(nested, None, {}, git_bad)
            self.assertIsNone(got)

    def test_remote_dry_run_needs_no_key_and_prints_the_plan(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = colab_batch.main([
                    "remote", "--dry-run", "--arms", "b0,v1", "--repeats", "2",
                    "--out", os.path.join(d, "grid.json"), "--session", "pele-test",
                ])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out)
        self.assertIn("session=pele-test", out)
        self.assertIn("trial 4/4", out)
        self.assertIn("colab stop", out)
        self.assertFalse(os.path.exists(d))

    def test_generated_bootstrap_compiles_and_uses_the_vm_python(self):
        src = colab_batch._bootstrap_sources(["run", "--arms", "b0,v1"])
        compile(src, "<bootstrap>", "exec")
        self.assertNotIn(sys.executable, src)
        self.assertIn("sys.executable, \"tools/colab_batch.py\"", src)

    def test_remote_failure_still_stops_its_session(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[0] == "git" and "archive" in cmd:
                out = cmd[cmd.index("-o") + 1]
                Path(out).write_bytes(b"archive")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")
            if "exec" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "exec failed")
            if "download" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "download failed")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"GEMINI_API_KEY": "not-a-real-key"}), mock.patch.object(
                    colab_batch.subprocess, "run", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = colab_batch.main([
                    "remote", "--out", os.path.join(d, "grid.json"), "--session", "pele-test",
                    "--colab", "/fake/colab", "--repeats", "1", "--arms", "v1",
                ])
        self.assertEqual(rc, 1)
        colab_calls = [c for c in calls if c[0] == "/fake/colab"]
        self.assertEqual([c[2] for c in colab_calls], ["new", "upload", "exec", "download", "stop"])
        self.assertIn("pele-test", colab_calls[-1])
        self.assertNotIn("GEMINI_API_KEY=not-a-real-key", buf.getvalue())

    def test_run_grid_real_loop_numbers_trials_from_one_and_makes_nested_json_out(self):
        # guards the non-dry-run loop: `enumerate(trials, 1)` is 1-based,
        # `grid_path.parent.mkdir(parents=True, exist_ok=True)` creates a
        # missing nested --json-out dir, and the final grid line is flushed
        seen = []
        printed = []

        def fake_trial(args, trial, index, total, out_dir, env):
            seen.append((trial["arm"], index, total))
            return {"arm": trial["arm"], "score": 1.0, "wall_s": 1.0, "error": None}

        with tempfile.TemporaryDirectory() as d:
            out_dir = Path(d) / "out"
            grid_path = Path(d) / "deep" / "nested" / "grid.json"
            self.assertFalse(grid_path.parent.exists())
            args = argparse.Namespace(
                arms="b0,v1", repeats=1, dry_run=False, task="tasks/beam-mini",
                model="gemini-helium", max_calls=3, out_dir=str(out_dir),
                json_out=str(grid_path), verify_extra=6, commit="deadbeef",
                min_interval=0.0, timeout_min=1.0, base_url=None)
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "not-a-real-key"}, clear=True), \
                    mock.patch.object(colab_batch, "_run_one_trial", side_effect=fake_trial), \
                    mock.patch("builtins.print",
                               side_effect=lambda *a, **k: printed.append((a, k))):
                rc = colab_batch.run_grid(args)
            self.assertEqual(rc, 0)
            grid = json.loads(grid_path.read_text())
        self.assertEqual(seen, [("b0", 1, 2), ("v1", 2, 2)])
        self.assertEqual([row["arm"] for row in grid["rows"]], ["b0", "v1"])
        grid_prints = [p for p in printed
                       if p[0] and str(p[0][0]).startswith("[batch] grid ->")]
        self.assertEqual(len(grid_prints), 1)
        self.assertEqual(grid_prints[0][0],
                         (f"[batch] grid -> {grid_path.resolve()}",))
        self.assertIs(grid_prints[0][1]["flush"], True)

    def test_remote_dry_run_default_out_path_git_kwargs_and_commit_returncode(self):
        # guards `out_path = ... if args.out else ROOT / "runs" / f"colab-batch-{now}.json"`
        # (path joins, not multiplications, when --out is omitted), the
        # `subprocess.run(..., capture_output=True, text=True, timeout=10)`
        # kwargs, and `commit = ... if done.returncode == 0 else None`
        git_ok = subprocess.CompletedProcess(["git"], 0, "deadbeef\n", "")
        git_bad = subprocess.CompletedProcess(["git"], 1, "", "not a repo")

        def dry_run(git_result):
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(colab_batch.subprocess, "run",
                                      return_value=git_result) as git, \
                    contextlib.redirect_stdout(buf):
                rc = colab_batch.main(["remote", "--dry-run", "--arms", "b0",
                                       "--repeats", "1", "--session", "pele-test"])
            return rc, buf.getvalue(), git

        rc, out, git = dry_run(git_ok)
        self.assertEqual(rc, 0)
        self.assertIn("commit=deadbeef", out)
        self.assertIn(f"grid would download to: {colab_batch.ROOT / 'runs'}", out)
        self.assertRegex(out, r"colab-batch-\d{8}-\d{6}\.json")
        cmd = git.call_args.args[0]
        self.assertEqual(cmd[:4], ["git", "-C", str(colab_batch.ROOT), "rev-parse"])
        kwargs = git.call_args.kwargs
        self.assertIs(kwargs["capture_output"], True)
        self.assertIs(kwargs["text"], True)
        self.assertEqual(kwargs["timeout"], 10)
        # a failing git rev-parse leaves commit unset (prints '?'), not stdout
        rc, out, _ = dry_run(git_bad)
        self.assertEqual(rc, 0)
        self.assertIn("commit=?", out)
        self.assertNotIn("deadbeef", out)

    def test_remote_dry_run_exec_timeout_uses_or_and_plus_and_times(self):
        # guards `exec_timeout = args.exec_timeout or max(900, int(args.timeout_min * 60 + 900))`
        # (or-not-and, plus-not-minus, times-not-divide) and the flushed DRY RUN print
        printed = []

        def fake_print(*args, **kwargs):
            printed.append((args, kwargs))

        def dry_run(extra):
            del printed[:]
            git_ok = subprocess.CompletedProcess(["git"], 0, "deadbeef\n", "")
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(colab_batch.subprocess, "run", return_value=git_ok), \
                    mock.patch("builtins.print", side_effect=fake_print):
                rc = colab_batch.main(["remote", "--dry-run", "--arms", "b0",
                                       "--repeats", "1", "--session", "pele-test"] + extra)
            return rc, list(printed)

        # default --timeout-min 20 -> 20*60 + 900 == 2100 (a killer for Add->Sub=900,
        # Mult->Div=900 and Or->And=None)
        rc, prints = dry_run([])
        self.assertEqual(rc, 0)
        texts = [str(p[0][0]) for p in prints if p[0]]
        timeout_lines = [t for t in texts if "exec_timeout=" in t]
        self.assertEqual(len(timeout_lines), 1)
        self.assertIn("exec_timeout=2100s", timeout_lines[0])
        # an explicit --exec-timeout wins over the computed default (Or->And would
        # instead fall through to max(900, 2100))
        rc, prints = dry_run(["--exec-timeout", "1234"])
        self.assertEqual(rc, 0)
        timeout_lines = [str(p[0][0]) for p in prints
                         if p[0] and "exec_timeout=" in str(p[0][0])]
        self.assertEqual(len(timeout_lines), 1)
        self.assertIn("exec_timeout=1234s", timeout_lines[0])
        # the DRY RUN banner is printed with flush=True
        banner = [p for p in prints if p[0] and "DRY RUN" in str(p[0][0])]
        self.assertEqual(len(banner), 1)
        self.assertIs(banner[0][1].get("flush"), True)

    def test_remote_archive_failure_reports_stderr_truncated_and_never_stops(self):
        # guards the git archive call `capture_output=True, text=True`, the
        # `(archived.stderr or archived.stdout)` order, and `allocated = False`
        # staying False so the finally block never issues `colab stop`
        runs = []

        def fake_run(cmd, **kwargs):
            runs.append((list(cmd), dict(kwargs)))
            if cmd[0] == "git" and "archive" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "stray stdout text", "fatal: boom")
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"GEMINI_API_KEY": "not-a-real-key"}), mock.patch.object(
                    colab_batch.subprocess, "run", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = colab_batch.main([
                    "remote", "--out", os.path.join(d, "grid.json"), "--session", "pele-test",
                    "--colab", "/fake/colab", "--repeats", "1", "--arms", "v1",
                ])
        text = buf.getvalue()
        self.assertEqual(rc, 1)
        archive_cmd, archive_kwargs = [r for r in runs if "archive" in r[0]][0]
        self.assertIs(archive_kwargs["capture_output"], True)
        self.assertIs(archive_kwargs["text"], True)
        self.assertIn("git archive failed: fatal: boom", text)
        self.assertNotIn("stray stdout text", text)
        # nothing was allocated, so no colab VM command (new/upload/stop) is issued
        colab_cmds = [c for c, _ in runs if c[0] == "/fake/colab"]
        self.assertEqual(colab_cmds, [])
        self.assertNotIn("stopping Colab session", text)

    def test_remote_new_failure_flushes_print_reports_stdout_and_stops_the_vm(self):
        # guards the `allocated = True` + allocating print's `flush=True`, the
        # `subprocess.run(base + ["new", ...], capture_output=True, text=True)` kwargs,
        # and the `(res.stderr or res.stdout)` order in the "colab new failed" message
        runs = []
        printed = []

        def fake_run(cmd, **kwargs):
            runs.append((list(cmd), dict(kwargs)))
            if cmd[0] == "git" and "archive" in cmd:
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"archive")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")
            if "new" in cmd:
                # empty stderr: the error text must fall back to stdout
                return subprocess.CompletedProcess(cmd, 1, "new stdout detail", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"GEMINI_API_KEY": "not-a-real-key"}), \
                mock.patch.object(colab_batch.subprocess, "run", side_effect=fake_run), \
                mock.patch("builtins.print",
                           side_effect=lambda *a, **k: printed.append((a, k))):
            rc = colab_batch.main([
                "remote", "--out", os.path.join(d, "grid.json"), "--session", "pele-test",
                "--colab", "/fake/colab", "--repeats", "1", "--arms", "v1",
            ])
        self.assertEqual(rc, 1)
        texts = [str(p[0][0]) for p in printed if p[0]]
        allocating = [p for p in printed
                      if p[0] and "allocating ephemeral CPU Colab VM" in str(p[0][0])]
        self.assertEqual(len(allocating), 1)
        self.assertIn("session pele-test", str(allocating[0][0][0]))
        self.assertIs(allocating[0][1].get("flush"), True)
        new_kwargs = [r for r in runs
                      if r[0][0] == "/fake/colab" and "new" in r[0]][0][1]
        self.assertIs(new_kwargs["capture_output"], True)
        self.assertIs(new_kwargs["text"], True)
        errors = [t for t in texts if "colab new failed" in t]
        self.assertEqual(len(errors), 1)
        self.assertIn("colab new failed: new stdout detail", errors[0])
        # the VM was flagged allocated before `colab new`, so the finally still stops it
        stop_cmds = [c for c, _ in runs if c[0] == "/fake/colab" and "stop" in c]
        self.assertEqual(len(stop_cmds), 1)
        self.assertIn("pele-test", stop_cmds[0])

    def test_remote_upload_print_is_flushed_after_a_successful_new(self):
        # guards `print(f"[remote] uploading {archive.name} ...", flush=True)`
        printed = []

        def fake_run(cmd, **kwargs):
            if cmd[0] == "git" and "archive" in cmd:
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"archive")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")
            if "download" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "download failed")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"GEMINI_API_KEY": "not-a-real-key"}), \
                mock.patch.object(colab_batch.subprocess, "run", side_effect=fake_run), \
                mock.patch("builtins.print",
                           side_effect=lambda *a, **k: printed.append((a, k))):
            rc = colab_batch.main([
                "remote", "--out", os.path.join(d, "grid.json"), "--session", "pele-test",
                "--colab", "/fake/colab", "--repeats", "1", "--arms", "v1",
            ])
        self.assertEqual(rc, 1)
        uploads = [p for p in printed if p[0] and "uploading" in str(p[0][0])]
        self.assertEqual(len(uploads), 1)
        self.assertIn("pele-repo.tar.gz", str(uploads[0][0][0]))
        self.assertIs(uploads[0][1].get("flush"), True)


if __name__ == "__main__":
    unittest.main()
