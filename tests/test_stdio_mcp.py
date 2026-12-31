# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline tests for stdio MCP servers in the gateway and the local session."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "not-a-real-key")

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import run_local  # noqa: E402
import serve  # noqa: E402
from local_session import LocalSession  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_stdio_fixture.py")


def server_spec(name="fixture", *extra):
    return {"name": name, "command": sys.executable,
            "args": [FIXTURE, *extra]}


def process_exists(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def wait_gone(pid, attempts=100):
    for _ in range(attempts):
        if not process_exists(pid):
            return True
        await asyncio.sleep(0.05)
    return False


def read_pid(path):
    for _ in range(200):
        try:
            with open(path) as fh:
                data = fh.read().strip()
            if data:
                return int(data)
        except OSError:
            pass
        import time
        time.sleep(0.02)
    raise AssertionError(f"fixture never wrote PID file {path}")


class StdioMCPTests(unittest.IsolatedAsyncioTestCase):

    async def test_discovers_and_calls_tools_then_reaps_process(self):
        with tempfile.TemporaryDirectory() as d:
            session = LocalSession("x", d, quiet=True, mcp_servers=[server_spec()])
            gateway = serve.MCPGateway(session)
            try:
                prompt = await gateway.connect()
                self.assertEqual(gateway.mode, "direct")
                self.assertIn("<server>__<tool>", prompt)
                names = [t["function"]["name"] for t in gateway.tool_specs()]
                self.assertEqual(names, ["fixture__lookup", "fixture__add"])
                self.assertEqual(await gateway.invoke("fixture__lookup", {"query": "beam"}),
                                 '{"query": "beam"}')
                self.assertEqual(await gateway.invoke("fixture__add", {"a": 2, "b": 3}), "5")
                proc = gateway.servers[0].proc
                pid = proc.pid
                self.assertTrue(process_exists(pid))
            finally:
                await gateway.close()
            self.assertTrue(await wait_gone(pid))
            self.assertEqual(gateway.servers, [])

    async def test_crashing_stdio_server_is_skipped_and_others_still_work(self):
        with tempfile.TemporaryDirectory() as d:
            session = LocalSession(
                "x", d, quiet=True,
                mcp_servers=[server_spec("bad", "--mode", "crash-on-init"),
                             server_spec("good")])
            gateway = serve.MCPGateway(session)
            try:
                await gateway.connect()
                self.assertEqual(gateway.mode, "direct")
                names = [t["function"]["name"] for t in gateway.tool_specs()]
                self.assertIn("good__lookup", names)
                self.assertFalse(any(name.startswith("bad__") for name in names))
                self.assertTrue(any("bad unavailable" in line for line in d_logs(session)))
                self.assertEqual(await gateway.invoke("good__add", {"a": 4, "b": 5}), "9")
            finally:
                await gateway.close()

    async def test_hung_discovery_times_out_and_reaps_the_process(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = os.path.join(d, "pid")
            session = LocalSession(
                "x", d, quiet=True,
                mcp_servers=[server_spec("slow", "--mode", "hang-on-init", "--pidfile", pidfile)])
            gateway = serve.MCPGateway(session)
            with mock.patch.object(serve, "MCP_CONNECT_SEC", 0.3):
                prompt = await asyncio.wait_for(gateway.connect(), timeout=5)
            self.assertEqual(prompt, "")
            self.assertEqual(gateway.by_name, {})
            self.assertTrue(any("timed out" in line for line in d_logs(session)))
            self.assertTrue(await wait_gone(read_pid(pidfile)))

    async def test_hung_tool_call_is_bounded_by_task_time_and_reaps(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = os.path.join(d, "pid")
            session = LocalSession(
                "x", d, quiet=True,
                mcp_servers=[server_spec("slow", "--mode", "hang-on-call", "--pidfile", pidfile)])
            gateway = serve.MCPGateway(session)
            try:
                await gateway.connect()
                session.time_left = lambda: 0.2
                result = await asyncio.wait_for(
                    gateway.invoke("slow__lookup", {"query": "beam"}), timeout=5)
                self.assertIn("timed out", result)
                self.assertTrue(await wait_gone(read_pid(pidfile)))
            finally:
                await gateway.close()

    async def test_solve_reaps_stdio_servers_when_it_returns(self):
        class Message:
            def __init__(self, content):
                self.content, self.tool_calls = content, None

            def model_dump(self, exclude_none=True):
                return {"role": "assistant", "content": self.content}

        async def create(**kwargs):
            return SimpleNamespace(
                usage=None,
                choices=[SimpleNamespace(message=Message("done"), finish_reason="stop")],
            )

        with tempfile.TemporaryDirectory() as d:
            pidfile = os.path.join(d, "pid")
            session = LocalSession(
                "Write output/report.md.", d, timeout_sec=60, quiet=True,
                mcp_servers=[server_spec("fixture", "--pidfile", pidfile)])
            saved = serve.client, serve.VERIFY, serve.MIN_INTERVAL, serve._sent
            serve.client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
            serve.VERIFY = False
            serve.MIN_INTERVAL = 0
            serve._sent.clear()
            try:
                result = await serve.solve(session)
            finally:
                serve.client, serve.VERIFY, serve.MIN_INTERVAL, serve._sent = saved
            self.assertEqual(result, "done")
            self.assertTrue(await wait_gone(read_pid(pidfile)))


def d_logs(session):
    return [text for kind, text in session.events if kind == "log"]


class _LoopbackProcess:
    """In-memory stand-in for a stdio child: records requests and answers ids."""

    def __init__(self):
        self.received = []
        self.returncode = None
        self._out = []
        self.stdin = self
        self.stdout = self

    def write(self, data):
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            message = json.loads(line)
            self.received.append(message)
            if "id" in message:
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": {}}
                self._out.append((json.dumps(reply) + "\n").encode("utf-8"))

    async def drain(self):
        return None

    def close(self):
        return None

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode

    async def readline(self):
        return self._out.pop(0) if self._out else b""


class _OneShotStderr:
    """Stand-in for a child's stderr pipe: yields queued chunks, then EOF."""

    def __init__(self, chunks):
        self._chunks = list(chunks)

    async def read(self, _size):
        return self._chunks.pop(0) if self._chunks else b""


class _SilentProcess(_LoopbackProcess):
    """A child that records writes but never answers and whose stdout ends at EOF."""

    def __init__(self, stderr_chunks):
        super().__init__()
        self.stderr = _OneShotStderr(stderr_chunks)

    def write(self, data):
        self.received.append(data)


class StdioMCPServerTests(unittest.IsolatedAsyncioTestCase):
    """The stdio client must frame JSON-RPC and render content like the gateway."""

    def stdio_server(self, spec=None, session=None):
        session = SimpleNamespace(workdir="/task/dir") if session is None else session
        return serve.StdioMCPServer(
            session, {"name": "loop", "command": "loop", **(spec or {})})

    def server_returning(self, result):
        server = self.stdio_server()

        async def call_tool(name, arguments):
            return result

        server.call_tool = call_tool
        return server

    def test_cwd_is_the_spec_cwd_else_the_session_workdir(self):
        self.assertEqual(self.stdio_server().cwd, "/task/dir")
        self.assertEqual(self.stdio_server({"cwd": "/elsewhere"}).cwd, "/elsewhere")
        self.assertIsNone(self.stdio_server(session=SimpleNamespace()).cwd)

    async def test_request_ids_count_up_from_one_and_notifications_have_none(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _LoopbackProcess()
        server.proc = proc
        self.assertEqual(await server.rpc("initialize", {"protocolVersion": "1"}), {})
        self.assertIsNone(await server.rpc("notifications/initialized", notify=True))
        self.assertEqual(await server.rpc("tools/list"), {})
        self.assertEqual([m.get("id") for m in proc.received], [1, None, 2])
        self.assertNotIn("id", proc.received[1])
        self.assertEqual(proc.received[2]["method"], "tools/list")

    async def test_resource_block_is_rendered_as_its_inner_resource_json(self):
        resource = {"uri": "file:///tmp/a.txt", "text": "beam data"}
        server = self.server_returning({
            "content": [{"type": "resource", "resource": resource}],
        })
        out = await server.call("lookup", {})
        self.assertEqual(out, json.dumps(resource))
        self.assertNotIn('"type": "resource"', out)

    async def test_resource_link_block_is_rendered_as_the_whole_link_item(self):
        link = {"type": "resource_link", "uri": "file:///tmp/b.txt", "name": "b.txt"}
        server = self.server_returning({"content": [link]})
        self.assertEqual(await server.call("lookup", {}), json.dumps(link))

    async def test_unprintable_content_kind_is_described_without_none(self):
        server = self.server_returning({
            "content": [{"type": "image", "data": "aa"}, {}],
        })
        out = await server.call("lookup", {})
        self.assertEqual(out, "[image content not shown]\n[unknown content not shown]")

    async def test_structured_content_only_fills_in_when_content_is_empty(self):
        with_text = self.server_returning({
            "content": [{"type": "text", "text": "hi"}],
            "structuredContent": {"n": 1},
        })
        self.assertEqual(await with_text.call("lookup", {}), "hi")
        without_text = self.server_returning({
            "content": [],
            "structuredContent": {"n": 1},
        })
        self.assertEqual(await without_text.call("lookup", {}), '{"n": 1}')
        no_content = self.server_returning({"content": []})
        self.assertEqual(await no_content.call("lookup", {}), "(no content)")

    async def test_stderr_drain_keeps_the_tail_of_a_dead_servers_output(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _SilentProcess([b"fatal: bad config\n", b""])
        await server._drain_stderr()
        self.assertIn("fatal: bad config", server._stderr_tail)

    async def test_early_exit_error_quotes_the_stderr_tail(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _SilentProcess([b"fatal: bad config\n", b""])
        await server._drain_stderr()
        with self.assertRaises(serve.taskbridge.MCPError) as ctx:
            await server.rpc("tools/list")
        message = str(ctx.exception)
        self.assertIn("closed its output", message)
        self.assertIn("fatal: bad config", message)


class RunLocalMCPSpecTests(unittest.TestCase):

    def test_parse_name_command_args(self):
        spec = run_local.parse_mcp_server('rul=/opt/bin/rul-mcp-wasm --stdio "--pack" "my pack.json"')
        self.assertEqual(spec, {"name": "rul", "command": "/opt/bin/rul-mcp-wasm",
                               "args": ["--stdio", "--pack", "my pack.json"]})
        with self.assertRaises(ValueError):
            run_local.parse_mcp_server("no-equals")

    def test_env_json_specs(self):
        raw = json.dumps([{"name": "a", "command": "x", "args": ["--y"]}])
        self.assertEqual(run_local.mcp_servers_from_env(raw)[0]["command"], "x")
        with self.assertRaises(ValueError):
            run_local.mcp_servers_from_env('{"name": "not-a-list"}')

    def test_local_session_keeps_only_dict_specs(self):
        with tempfile.TemporaryDirectory() as d:
            session = LocalSession("x", d, quiet=True, mcp_servers=[{"name": "a", "command": "x"}, "nope"])
            self.assertEqual(session.mcp_servers, [{"name": "a", "command": "x"}])


if __name__ == "__main__":
    unittest.main()
