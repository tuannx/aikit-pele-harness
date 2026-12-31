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

    async def test_an_empty_url_does_not_shadow_a_stdio_command(self):
        with tempfile.TemporaryDirectory() as d:
            session = LocalSession(
                "x", d, quiet=True,
                mcp_servers=[{**server_spec("fixture"), "url": ""}])
            gateway = serve.MCPGateway(session)
            try:
                await gateway.connect()
                self.assertEqual(gateway.mode, "direct")
                self.assertEqual(
                    [t["function"]["name"] for t in gateway.tool_specs()],
                    ["fixture__lookup", "fixture__add"])
                self.assertEqual(
                    await gateway.invoke("fixture__add", {"a": 1, "b": 2}), "3")
            finally:
                await gateway.close()

    async def test_discovery_never_mixes_up_command_and_url_specs(self):
        with tempfile.TemporaryDirectory() as d:
            session = LocalSession(
                "x", d, quiet=True,
                mcp_servers=[{"name": "bad", "command": 123}])
            gateway = serve.MCPGateway(session)
            try:
                prompt = await gateway.connect()
            finally:
                await gateway.close()
            self.assertEqual(prompt, "")
            self.assertEqual(gateway.mode, "none")
            self.assertEqual(gateway.by_name, {})
            self.assertEqual(d_logs(session), [])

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


class _LateStderrProcess(_LoopbackProcess):
    """A child whose stderr looks absent at first glance, then is a live pipe.

    A guard that inspects stderr exactly once must give up on this child;
    only a guard that skips the check would read the queued chunk.
    """

    def __init__(self, chunks):
        super().__init__()
        self._pipe = _OneShotStderr(chunks)
        self._looks = 0

    @property
    def stderr(self):
        self._looks += 1
        return None if self._looks == 1 else self._pipe


class _CountingStderrProcess(_LoopbackProcess):
    """A child whose stderr accessor counts how often the drain looks at it."""

    def __init__(self, chunks):
        super().__init__()
        self._pipe = _OneShotStderr(chunks)
        self.looks = 0

    @property
    def stderr(self):
        self.looks += 1
        return self._pipe


class _BlockedStderr:
    """A stderr pipe whose read never returns, keeping the drain task pending."""

    def __init__(self):
        self.reading = asyncio.Event()

    async def read(self, _size):
        self.reading.set()
        await asyncio.Event().wait()


class _PingFirstProcess(_LoopbackProcess):
    """A child that emits a server->client request before answering a client call."""

    PING_ID = 9001

    def write(self, data):
        message = json.loads(data.decode("utf-8"))
        self.received.append(message)
        if "id" not in message or "method" not in message:
            return  # a notification, or the client's own answer to the ping
        self._out.append((json.dumps({
            "jsonrpc": "2.0", "id": self.PING_ID, "method": "ping",
        }) + "\n").encode("utf-8"))
        self._out.append((json.dumps({
            "jsonrpc": "2.0", "id": message["id"], "result": {"ok": True},
        }) + "\n").encode("utf-8"))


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

    async def test_stderr_drain_gives_up_on_a_child_without_a_stderr_pipe(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _LateStderrProcess([b"never a real tail\n", b""])
        await server._drain_stderr()
        self.assertEqual(server._stderr_tail, "")

    async def test_stderr_drain_keeps_one_stream_for_the_whole_drain(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _CountingStderrProcess([b"first\n", b"second\n", b""])
        await server._drain_stderr()
        self.assertEqual(server.proc.looks, 1)
        self.assertEqual(server._stderr_tail, "first\nsecond\n")

    async def test_early_exit_error_quotes_the_stderr_tail(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _SilentProcess([b"fatal: bad config\n", b""])
        await server._drain_stderr()
        with self.assertRaises(serve.taskbridge.MCPError) as ctx:
            await server.rpc("tools/list")
        message = str(ctx.exception)
        self.assertIn("closed its output", message)
        self.assertIn("fatal: bad config", message)

    async def test_server_initiated_request_is_answered_so_the_server_never_waits(
        self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _PingFirstProcess()
        server.proc = proc
        self.assertEqual(await server.rpc("tools/list"), {"ok": True})
        answers = [m for m in proc.received if m.get("id") == proc.PING_ID]
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["error"]["code"], -32601)
        self.assertNotIn("result", answers[0])

    async def test_write_reports_a_missing_process_or_stdin_as_an_mcp_error(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        with self.assertRaises(serve.taskbridge.MCPError) as ctx:
            await server._write({"jsonrpc": "2.0", "method": "tools/list"})
        self.assertIn("not running", str(ctx.exception))
        proc = _LoopbackProcess()
        proc.stdin = None
        server.proc = proc
        with self.assertRaises(serve.taskbridge.MCPError):
            await server._write({"jsonrpc": "2.0", "method": "tools/list"})
        self.assertEqual(proc.received, [])

    async def test_read_reply_requires_a_live_process_with_stdout(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        with self.assertRaises(AssertionError):
            await server._read_reply("tools/list", 1)
        server.proc = SimpleNamespace(stdout=None)
        with self.assertRaises(AssertionError):
            await server._read_reply("tools/list", 1)

    async def test_output_eof_yields_to_the_loop_without_sleeping(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _SilentProcess([b""])
        with mock.patch.object(serve.asyncio, "sleep", new=mock.AsyncMock()) as sleeper:
            with self.assertRaises(serve.taskbridge.MCPError):
                await server.rpc("tools/list")
        sleeper.assert_awaited_with(0)

    async def test_rpc_without_a_process_names_the_method_and_says_not_running(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        with self.assertRaises(serve.taskbridge.MCPError) as ctx:
            await server.rpc("tools/list")
        self.assertEqual(str(ctx.exception), "tools/list: stdio server loop is not running")

    async def test_rpc_refuses_after_close_even_with_a_process_attached(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _LoopbackProcess()
        server.proc = proc
        server._closed = True
        with self.assertRaises(serve.taskbridge.MCPError):
            await server.rpc("tools/list")
        self.assertEqual(proc.received, [])

    async def test_output_eof_closes_the_server_while_other_errors_keep_it_open(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        server.proc = _SilentProcess([b""])
        with self.assertRaises(serve.taskbridge.MCPError) as ctx:
            await server.rpc("tools/list")
        self.assertIn("closed its output", str(ctx.exception))
        self.assertTrue(server._closed)
        self.assertIsNone(server.proc)

        other = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _LoopbackProcess()
        other.proc = proc

        async def refuse(_message):
            raise serve.taskbridge.MCPError("closed its input: pipe gone")

        other._write = refuse
        with self.assertRaises(serve.taskbridge.MCPError):
            await other.rpc("tools/list")
        self.assertFalse(other._closed)
        self.assertIs(other.proc, proc)

    async def test_close_cancels_a_still_running_stderr_drain_task(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _LoopbackProcess()
        pipe = _BlockedStderr()
        proc.stderr = pipe
        server.proc = proc
        drain = asyncio.create_task(server._drain_stderr())
        server._stderr_task = drain
        await pipe.reading.wait()
        try:
            await server.close()
            cancelled = drain.cancelled()
        finally:
            if not drain.done():
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
        self.assertTrue(cancelled)
        self.assertIsNone(server._stderr_task)

    async def test_close_marks_the_server_closed_and_is_idempotent(self):
        server = self.stdio_server(session=SimpleNamespace(workdir=None))
        proc = _LoopbackProcess()
        server.proc = proc
        await server.close()
        self.assertTrue(server._closed)
        self.assertIsNone(server.proc)
        self.assertEqual(proc.returncode, 0)
        await server.close()
        self.assertTrue(server._closed)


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
