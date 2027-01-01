"""pit_mcp.py: the tool that shows the improvement agent which mutants its tests still miss."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import auto_improve  # noqa: E402
import pele_improve_loop as loop  # noqa: E402
import pit_mcp  # noqa: E402
import py_pit  # noqa: E402

SOURCE = "def f(x):\n  return x + 5\n\n\ndef g(x):\n  return x * 5\n"
HEAD = "import unittest, calc\nclass T(unittest.TestCase):\n  def test(self):\n"
F, G = "    self.assertEqual(calc.f(1), 6)\n", "    self.assertEqual(calc.g(2), 10)\n"


class PitMcpTests(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.repo = Path(tmp.name) / "repo"
    self.repo.mkdir()
    (self.repo / "calc.py").write_text(SOURCE, encoding="utf-8")
    self._tests("    pass\n")
    self.cmd = f"{sys.executable} -m unittest test_calc.py"
    self.config = {"worktree": str(self.repo), "target": "calc.py", "test_cmd": self.cmd, "max_mutants": 120, "work_s": 600,
                   "survivors": py_pit.run_mutation_suite(self.repo, "calc.py", self.cmd)["survivors"]}

  def _tests(self, body):
    (self.repo / "test_calc.py").write_text(HEAD + body, encoding="utf-8")

  def test_each_call_checks_what_is_still_missed_and_at_the_end_everything(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self.assertEqual(len(check.alive), 2)
    self._tests(F)
    out = check.run()
    self.assertEqual((out["still_missed"], out["not_checked_in_time"]), (1, 0))
    self.assertEqual(out["mutants"], ["L6:9 binop Mult->Div | return x * 5"])
    self._tests(G)  # the last one is caught, but f is not tested any more
    self.assertEqual(check.run()["mutants"], ["L2:9 binop Add->Sub | return x + 5"])
    self._tests(F + G)
    self.assertEqual(check.run()["still_missed"], 0)

  def test_checking_everything_again_goes_on_where_it_stopped(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(F + G)
    real, asked = py_pit.run_mutation_suite, []

    def suite(*args, only, deadline, **kwargs):
      asked.append(only and len(only))
      return real(*args, only=only, deadline=0 if len(asked) == 2 else None, **kwargs)  # no time for the check of everything
    with mock.patch.object(pit_mcp.py_pit, "run_mutation_suite", suite):
      self.assertEqual(check.run()["not_checked_in_time"], 2)
      self.assertEqual(check.run()["not_checked_in_time"], 0)
      self.assertEqual(asked, [2, None, 2])

  def test_going_back_to_earlier_tests_does_not_hide_what_they_miss(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(G)
    self.assertEqual(check.run()["still_missed"], 1)  # f
    check.all_checked_with = check._test_files()  # as after a check of everything that ran out of time before g
    check.alive = {site for site in map(py_pit.site_key, self.config["survivors"])}
    self._tests(F)
    self.assertEqual(check.run()["still_missed"], 1)  # g; f is caught for now
    self._tests(G)
    self.assertEqual(check.run()["mutants"], ["L2:9 binop Add->Sub | return x + 5"])

  def test_without_time_to_check_everything_again_it_says_so(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(F + G)
    real = py_pit.run_mutation_suite
    with mock.patch.object(pit_mcp, "CALL_BUDGET_S", 0), \
        mock.patch.object(pit_mcp.py_pit, "run_mutation_suite", lambda *a, deadline, **k: real(*a, **k)):
      self.assertIn("Call again", check.run()["note"])
    self.assertNotIn("note", check.run())

  def test_a_changed_module_is_checked_from_the_start(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(F + G)
    self.assertEqual(check.run()["still_missed"], 0)
    (self.repo / "calc.py").write_text("\n" + SOURCE, encoding="utf-8")
    self._tests(F)
    self.assertEqual(check.run()["mutants"], ["L7:9 binop Mult->Div | return x * 5"])

  def test_mutants_left_at_the_deadline_stay_on_the_list(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(F + G)
    with mock.patch.object(pit_mcp, "CALL_BUDGET_S", 0):
      out = check.run()
    self.assertEqual((out["still_missed"], out["not_checked_in_time"]), (0, 2))
    out = check.run()
    self.assertEqual((out["still_missed"], out["not_checked_in_time"]), (0, 0))

  def test_the_agent_is_told_when_to_finish(self):
    check = pit_mcp.SurvivorCheck(self.config)
    self._tests(F + G)
    self.assertRegex(check.run()["next"], r"^(10|9)\.\d minutes left")
    check.stop_at = pit_mcp.time.monotonic() + 25  # enough for this check, not for another edit
    self.assertEqual((check.run() | {"mutants": []}), {"still_missed": 0, "not_checked_in_time": 0, "mutants": [], "next": pit_mcp.STOP})
    check.stop_at = pit_mcp.time.monotonic()
    with mock.patch.object(pit_mcp.py_pit, "run_mutation_suite", side_effect=AssertionError("must not run")):
      self.assertEqual(check.run(), {"next": pit_mcp.STOP})

  def test_problems_are_explained_and_the_server_keeps_running(self):
    config = self.repo.parent / "config.json"
    config.write_text(json.dumps(self.config), encoding="utf-8")
    call = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "surviving_mutants", "arguments": {}}}
    server = subprocess.Popen([sys.executable, pit_mcp.__file__, str(config)], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    self.addCleanup(server.stdout.close)
    self.addCleanup(server.wait, 20)
    self.addCleanup(server.stdin.close)

    def ask(msg):
      server.stdin.write(json.dumps({"id": 1, **msg}) + "\n")
      server.stdin.flush()
      return json.loads(server.stdout.readline())
    self.assertEqual(ask({"method": "initialize"})["result"]["serverInfo"]["name"], "py-pit")
    server.stdin.write('{"method": "notifications/initialized"}\n')  # gets no answer
    self.assertEqual([t["name"] for t in ask({"method": "tools/list"})["result"]["tools"]], ["surviving_mutants"])
    self.assertIn("error", ask({"method": "tools/call", "params": {"name": "other"}}))
    for body, why in (("    self.assertEqual(calc.f(1), 7)\n", "fail or time out on the correct code"),
                      ("    self.assertIn('x + 5', open('calc.py').read())\n", "reads the source text")):
      self._tests(body)
      result = ask(call)["result"]
      self.assertTrue(result["isError"])
      self.assertIn(why, result["content"][0]["text"])
    (self.repo / "calc.py").write_text("y = 1" + " + 1" * 5000 + "\n", encoding="utf-8")
    self.assertTrue(ask(call)["result"]["isError"])  # too deep for the scorer
    (self.repo / "calc.py").write_text("def f(:\n", encoding="utf-8")
    self.assertIn("SyntaxError", ask(call)["result"]["content"][0]["text"])
    (self.repo / "calc.py").write_text(SOURCE, encoding="utf-8")
    self._tests(F + G)
    result = ask(call)["result"]
    self.assertFalse(result["isError"])
    self.assertEqual(json.loads(result["content"][0]["text"])["still_missed"], 0)

  def test_the_loop_attaches_it_instead_of_the_default_servers(self):
    baseline = {"py_pit_target": "verify.py", "py_pit_survivors": self.config["survivors"]}
    with tempfile.TemporaryDirectory() as d:
      args = loop._feedback_mcp_args(d, self.repo, baseline)
      config = json.loads(Path(args[-1].split()[-1]).read_text(encoding="utf-8"))
      self.assertEqual(len(pit_mcp.SurvivorCheck({**config, "target": "calc.py"}).alive), 2)
    self.assertEqual((config["worktree"], config["max_mutants"]), (str(self.repo), 0))
    self.assertIn("tests/test_verify_paths.py", config["test_cmd"])
    self.assertGreater(int(args[args.index("--mcp-timeout-ms") + 1]), pit_mcp.CALL_BUDGET_S * 1000)
    self.assertGreater(loop.AGENT_TIMEOUT_S, config["work_s"] + pit_mcp.CALL_BUDGET_S)
    cmd = auto_improve.build_alien_harness_live_cmd("ah", self.repo, "db", "p", "m", "", "", "K", args)
    self.assertEqual([c.split("=")[0] for c in cmd if c.startswith(("py-pit=", "pele-calc=", "pit-flaky="))], ["py-pit"])

  @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is part of macOS")
  def test_the_sandbox_lets_a_test_that_hangs_be_killed_with_its_children(self):
    with tempfile.TemporaryDirectory() as d:
      prefix = loop._feedback_sandbox_cmd(d).split()
      pid_file = Path(d).resolve() / "tmp" / "pid"
      hang = (f"import subprocess, time; p = subprocess.Popen(['sleep', '60'], start_new_session=True); "
              f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(60)")
      script = (f"import sys, shlex; sys.path.insert(0, {str(loop.ROOT / 'tools')!r}); import py_pit, pathlib; "
                f"print(py_pit._run_test_cmd(pathlib.Path('.'), shlex.join([sys.executable, '-c', {hang!r}]), 5))")
      result = subprocess.run([*prefix, sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
      self.assertEqual((result.stdout, result.stderr), ("TIMEOUT\n", ""))
      alive = subprocess.run(["ps", "-o", "stat=", "-p", pid_file.read_text()], capture_output=True, text=True).stdout.strip()
      self.assertIn(alive[:1], ("", "Z"))

  @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is part of macOS")
  def test_the_tests_it_runs_cannot_write_connect_or_kill_outside(self):
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
      (Path(outside) / "readable").write_text("x")
      self._tests(f"""{F}{G}    import os, pathlib, socket, subprocess
    self.assertEqual(pathlib.Path({outside!r}, "readable").read_text(), "x")
    pathlib.Path("here").write_text("x")
    for blocked in (lambda: pathlib.Path({outside!r}, "left").write_text("x"),
                    lambda: socket.create_connection(("192.0.2.1", 9), timeout=5), lambda: os.kill({os.getpid()}, 0),
                    lambda: subprocess.run(["/usr/bin/security", "help"]), lambda: subprocess.run(["/bin/launchctl", "help"])):
      with self.assertRaises(PermissionError):
        blocked()
    with socket.create_server(("127.0.0.1", 0)) as s, socket.create_connection(s.getsockname()):
      pass
""")
      config = Path(d) / "config.json"
      config.write_text(json.dumps(self.config), encoding="utf-8")
      cmd = [*loop._feedback_sandbox_cmd(d).split(), sys.executable, pit_mcp.__file__, str(config)]
      call = json.dumps({"id": 1, "method": "tools/call", "params": {"name": "surviving_mutants"}}) + "\n"
      answer = subprocess.run(cmd, input=call, capture_output=True, text=True, timeout=60)
      self.assertIn('\\"still_missed\\": 0', answer.stdout, answer.stderr)
      self.assertEqual(os.listdir(outside), ["readable"])


class OutputLimitTests(unittest.TestCase):
  def test_only_a_lower_limit_is_raised(self):
    for body, limit, expected in (
        (b'{"max_tokens":4096,"stream":true}', 16000, {"max_tokens": 16000, "stream": True}),
        (b'{"max_tokens":4096}', 0, {"max_tokens": 4096}),
        (b'{"max_tokens":32000}', 16000, {"max_tokens": 32000}),
        (b'{"stream":true}', 16000, {"stream": True}),
        (b'{"max_tokens":null}', 16000, {"max_tokens": None}),
        (b"[1]", 16000, [1]),
    ):
      self.assertEqual(json.loads(auto_improve._raise_output_limit(body, limit)), expected)
    self.assertEqual(auto_improve._raise_output_limit(b"", 16000), b"")

  def test_only_what_every_event_repeats_is_dropped(self):
    def event(delta, finish=None, **more):
      return b"data: " + json.dumps({
          "id": "i" * 36, "object": "chat.completion.chunk", "created": 1, "model": "m", "system_fingerprint": "f" * 32,
          "choices": [{"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}], "usage": None, **more}).encode() + b"\n"
    call = {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "edit", "arguments": "{}"}}]}
    usage = {"completion_tokens": 7}
    for line, choices, rest in (
        (event({"content": None, "reasoning_content": " \u1ebf"}), [{"index": 0, "delta": {"reasoning_content": " \u1ebf"}}], {}),
        (event(call), [{"index": 0, "delta": call}], {}),
        (event({"content": ""}, "length", usage=usage), [{"index": 0, "delta": {"content": ""}, "finish_reason": "length"}], {"usage": usage}),
        (event({}, choices=[], usage=usage), [], {"usage": usage}),
    ):
      short = auto_improve._shorten_stream_line(line)
      self.assertTrue(short.startswith(b"data: {") and short.endswith(b"}\n"), short)
      self.assertEqual(json.loads(short[6:]), {"model": "m", "choices": choices, **rest})
    # 64,000 tokens have to fit into the 16 MiB that alien-harness reads.
    self.assertLess(len(auto_improve._shorten_stream_line(event({"content": None, "reasoning_content": " word"}))) * 64_000, 16 << 20)
    for line in (b"\n", b"data: [DONE]\n", b": keep-alive\n", b"data: {broken\n", b'data: {"id":"1","error":{"message":"x"}}\n', b""):
      self.assertEqual(auto_improve._shorten_stream_line(line), line)

  def test_the_bridge_raises_the_limit_and_shortens_the_answer(self):
    seen = []
    long = b'data: {"id":"1","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n'

    class Api(BaseHTTPRequestHandler):
      def do_POST(self):  # noqa: N802
        seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Length", str(len(long) + 15))
        self.end_headers()
        self.wfile.write(long + b"\ndata: [DONE]\n")

      def log_message(self, *a):
        pass
    api = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    self.addCleanup(api.server_close)
    self.addCleanup(api.shutdown)
    connect = auto_improve.http.client.HTTPConnection
    with mock.patch.object(auto_improve.sys, "platform", "darwin"), \
        mock.patch.object(auto_improve.os.path, "isfile", return_value=False), \
        mock.patch.object(auto_improve.http.client, "HTTPSConnection",
                          lambda *_a, **_k: connect("127.0.0.1", api.server_port, timeout=10)), \
        auto_improve._macos_tls_bridge_if_needed("deepseek", "", 16000) as base:
      client = connect("127.0.0.1", int(base.rpartition(":")[2]), timeout=10)
      self.addCleanup(client.close)
      client.request("POST", "/v1/chat", body=b'{"max_tokens":4096}')
      self.assertEqual(client.getresponse().read(), b'data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n')
    self.assertEqual(seen, [{"max_tokens": 16000}])


if __name__ == "__main__":
  unittest.main()
