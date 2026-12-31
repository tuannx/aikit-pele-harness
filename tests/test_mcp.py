# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline tests for the task MCP gateway (no network or API key needed)."""
import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx2
import openai

os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "not-a-real-key")

import serve  # noqa: E402
from local_session import LocalSession  # noqa: E402


class FakeMCP:
  """A tiny in-memory Streamable-HTTP MCP server for the gateway to call."""

  def __init__(self, tools, fail=False, page_size=100, instructions=None):
    self.tools = tools
    self.fail = fail
    self.page_size = page_size
    self.instructions = instructions
    self.requests = []
    self.calls = []

  def respond(self, message, headers):
    self.requests.append((message.get("method"), message, dict(headers or {})))
    if self.fail:
      return {
          "status": 500, "headers": {}, "body": b"unavailable",
          "truncated": False,
      }
    method = message.get("method")
    if "id" not in message:  # a JSON-RPC notification
      return {"status": 202, "headers": {}, "body": b"", "truncated": False}
    if method == "initialize":
      result = {
          "protocolVersion": "2025-06-18",
          "capabilities": {},
          "serverInfo": {"name": "fake", "version": "1"},
      }
      if self.instructions is not None:
        result["instructions"] = self.instructions
    elif method == "tools/list":
      cursor = int((message.get("params") or {}).get("cursor") or 0)
      page = self.tools[cursor:cursor + self.page_size]
      result = {"tools": page}
      if cursor + self.page_size < len(self.tools):
        result["nextCursor"] = str(cursor + self.page_size)
    elif method == "tools/call":
      params = message["params"]
      self.calls.append((params["name"], params.get("arguments")))
      result = {"content": [{
          "type": "text",
          "text": f"{params['name']}: "
                  f"{json.dumps(params.get('arguments') or {}, sort_keys=True)}",
      }]}
    else:
      result = {}
    return {
        "status": 200,
        "headers": {
            "Content-Type": "application/json",
            "Mcp-Session-Id": "session-1",
        },
        "body": json.dumps({
            "jsonrpc": "2.0", "id": message["id"], "result": result,
        }).encode(),
        "truncated": False,
    }


class FakeSession:
  def __init__(self, servers):
    self.mcp_servers = [
        {"name": url.rstrip("/").rsplit("/", 1)[-1], "url": url}
        for url in servers
    ]
    self.logs = []
    self.fakes = servers
    self.cancel = False

  async def log(self, text):
    self.logs.append(text)

  def time_left(self):
    return None

  async def http(self, url, method="POST", headers=None, body=b"", timeout_sec=120):
    if self.cancel:
      raise serve.taskbridge.Cancelled()
    if url not in self.fakes:
      raise AssertionError(f"unexpected URL {url}")
    return self.fakes[url].respond(json.loads(body), headers)


def tool_schema(name="lookup", description="Look up a document."):
  return {
      "name": name,
      "description": description,
      "inputSchema": {
          "type": "object",
          "properties": {"query": {"type": "string"}},
          "required": ["query"],
      },
  }


class MCPGatewayTests(unittest.IsolatedAsyncioTestCase):

  async def test_small_catalog_is_direct_and_calls_the_server(self):
    fake = FakeMCP([tool_schema()], page_size=1)
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    prompt = await gateway.connect()
    self.assertEqual(gateway.mode, "direct")
    self.assertTrue(gateway.direct)
    self.assertIn("<server>__<tool>", prompt)
    self.assertEqual(len(gateway.tool_specs()), 1)
    self.assertEqual(gateway.tool_specs()[0]["function"]["name"], "docs__lookup")
    args = gateway.tool_specs()[0]["function"]["parameters"]
    self.assertEqual(args["required"], ["query"])

    out = await gateway.invoke("docs__lookup", {"query": "beam"})
    self.assertEqual(out, 'lookup: {"query": "beam"}')
    self.assertEqual(fake.calls, [("lookup", {"query": "beam"})])
    methods = [request[0] for request in fake.requests]
    self.assertEqual(methods[0], "initialize")
    self.assertIn("notifications/initialized", methods)
    self.assertIn("tools/list", methods)
    self.assertNotIn("mcp-session-id", fake.requests[0][2])
    self.assertEqual(
        fake.requests[1][2].get("Mcp-Session-Id"), "session-1")
    self.assertEqual(
        fake.requests[2][2].get("MCP-Protocol-Version"), "2025-06-18")

  async def test_mcp_names_are_sanitized_unique_and_at_most_64_chars(self):
    tools = [
        {"name": "read/file", "description": "a", "inputSchema": {}},
        {"name": "read file", "description": "b", "inputSchema": {}},
        {"name": "x" * 100, "description": "c", "inputSchema": {}},
    ]
    fake = FakeMCP(tools)
    session = FakeSession({"http://fake/a.b": fake})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    names = [spec["function"]["name"] for spec in gateway.tool_specs()]
    self.assertEqual(len(names), len(set(names)))
    self.assertTrue(all(len(name) <= 64 for name in names))
    self.assertIn("a_b__read_file", names)
    self.assertIn("a_b__read_file_2", names)

  async def test_large_catalog_uses_find_and_call_without_dumping_schemas(self):
    fake = FakeMCP([tool_schema("first", "Look up a document."),
                    tool_schema("second", "Find a supplier.")])
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    with mock.patch.object(serve, "DIRECT_MCP_CHARS", 10):
      prompt = await gateway.connect()
    self.assertEqual(gateway.mode, "catalog")
    self.assertFalse(gateway.direct)
    self.assertIn("mcp_find", prompt)
    self.assertIn("docs__first", prompt)
    self.assertEqual(gateway.tool_specs(), serve.MCP_TOOLS)
    found = await gateway.invoke("mcp_find", {"query": "document"})
    self.assertIn("docs__first", found)
    self.assertIn('"query"', found)
    out = await gateway.invoke(
        "mcp_call",
        {"tool": "docs__second", "arguments": '{"query": "acme"}'},
    )
    self.assertEqual(out, 'second: {"query": "acme"}')
    self.assertEqual(fake.calls[-1], ("second", {"query": "acme"}))
    bad = await gateway.invoke("mcp_call", {"tool": "docs__missing"})
    self.assertTrue(bad.startswith("error:"))

  async def test_find_bounds_one_oversized_schema_without_a_clip_marker_in_json(self):
    huge = tool_schema()
    huge["inputSchema"]["properties"]["query"]["description"] = "x" * 30000
    session = FakeSession({"http://fake/docs": FakeMCP([huge])})
    gateway = serve.MCPGateway(session)
    with mock.patch.object(serve, "DIRECT_MCP_CHARS", 10):
      await gateway.connect()
    found = await gateway.invoke("mcp_find", {"query": "lookup"})
    self.assertLessEqual(len(found), serve.RESULT_CHARS)
    self.assertIn("schema truncated", found)
    self.assertNotIn("characters cut", found)

  async def test_failed_server_is_skipped_without_aborting_the_task(self):
    fake = FakeMCP([tool_schema()], fail=True)
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    prompt = await gateway.connect()
    self.assertEqual(prompt, "")
    self.assertEqual(gateway.by_name, {})
    self.assertEqual(gateway.mode, "none")
    self.assertTrue(any("unavailable" in line for line in session.logs))

  async def test_stalled_discovery_is_bounded_and_cancel_is_not_swallowed(self):
    class SlowSession(FakeSession):
      async def http(self, *args, **kwargs):
        await asyncio.sleep(30)

    slow = SlowSession({"http://fake/docs": FakeMCP([tool_schema()])})
    gateway = serve.MCPGateway(slow)
    with mock.patch.object(serve, "MCP_CONNECT_SEC", 0.05):
      prompt = await gateway.connect()
    self.assertEqual(prompt, "")
    self.assertTrue(any("timed out" in line for line in slow.logs))

    fake = FakeMCP([tool_schema()])
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    session.cancel = True
    with self.assertRaises(serve.taskbridge.Cancelled):
      await gateway.connect()

    session.cancel = False
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    session.cancel = True
    with self.assertRaises(serve.taskbridge.Cancelled):
      await gateway.invoke("docs__lookup", {"query": "beam"})

  async def test_name_starting_with_a_digit_is_prefixed(self):
    session = FakeSession({"http://fake/3d": FakeMCP([tool_schema()])})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    self.assertEqual(
        [t["function"]["name"] for t in gateway.tool_specs()],
        ["_3d__lookup"],
    )

  async def test_server_specs_need_a_non_empty_string_url_or_command(self):
    fake = FakeMCP([tool_schema()])
    for spec in ({"name": "blank", "url": ""},
                 {"name": "numeric", "url": 123},
                 {"name": "badcmd", "command": 123}):
      session = FakeSession({"http://fake/docs": fake})
      session.mcp_servers = [spec]
      gateway = serve.MCPGateway(session)
      prompt = await gateway.connect()
      self.assertEqual(prompt, "", spec)
      self.assertEqual(gateway.mode, "none", spec)
      self.assertEqual(gateway.by_name, {}, spec)
      self.assertEqual(session.logs, [], spec)

  async def test_discovery_budget_shrinks_to_one_second_near_wrap_up(self):
    fake = FakeMCP([tool_schema()])
    session = FakeSession({"http://fake/docs": fake})
    session.time_left = lambda: 0.5
    gateway = serve.MCPGateway(session)
    real_wait_for = asyncio.wait_for
    timeouts = []

    async def spy(awaitable, timeout=None):
      timeouts.append(timeout)
      return await real_wait_for(awaitable, timeout)

    with mock.patch.object(serve, "MCP_CONNECT_SEC", 30.0), \
        mock.patch.object(serve.asyncio, "wait_for", new=spy):
      await gateway.connect()
    self.assertEqual(len(timeouts), 1)
    self.assertGreater(timeouts[0], 0.0)
    self.assertLessEqual(timeouts[0], 1.0)
    self.assertEqual(gateway.mode, "direct")

  async def test_discovery_stops_when_the_time_budget_is_exactly_exhausted(self):
    fake = FakeMCP([tool_schema()])
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    clock = mock.Mock(side_effect=[100.0, 100.0 + serve.MCP_CONNECT_SEC])
    with mock.patch.object(serve, "time", SimpleNamespace(monotonic=clock)):
      prompt = await gateway.connect()
    self.assertEqual(prompt, "")
    self.assertEqual(gateway.by_name, {})
    self.assertEqual(gateway.mode, "none")
    self.assertTrue(
        any("time budget exhausted" in line for line in session.logs),
        session.logs)
    self.assertFalse(any("timed out" in line for line in session.logs))
    self.assertEqual(fake.requests, [])

  async def test_tool_schema_without_a_type_is_wrapped_as_an_object_schema(self):
    tools = [
        {"name": "schemaless", "description": "No declared type",
         "inputSchema": {"properties": {"x": {"type": "string"}}}},
        tool_schema("typed"),
    ]
    session = FakeSession({"http://fake/docs": FakeMCP(tools)})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    params = {spec["function"]["name"]: spec["function"]["parameters"]
              for spec in gateway.tool_specs()}
    self.assertEqual(params["docs__schemaless"]["type"], "object")
    self.assertEqual(params["docs__schemaless"]["properties"],
                     {"x": {"type": "string"}})
    self.assertEqual(params["docs__typed"]["type"], "object")
    self.assertEqual(params["docs__typed"]["required"], ["query"])

  async def test_tool_description_falls_back_to_the_original_name(self):
    tools = [
        tool_schema("described", "Look up a document."),
        {"name": "bare", "inputSchema": {"type": "object", "properties": {}}},
    ]
    session = FakeSession({"http://fake/docs": FakeMCP(tools)})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    described = {spec["function"]["name"]: spec["function"]["description"]
                 for spec in gateway.tool_specs()}
    self.assertEqual(described["docs__described"], "Look up a document.")
    self.assertEqual(described["docs__bare"], "bare")

  async def test_mcp_tool_call_is_bounded_by_remaining_task_time(self):
    session = FakeSession({"http://fake/docs": FakeMCP([tool_schema()])})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    server = gateway.servers[0]

    async def stalled(*args):
      await asyncio.sleep(30)

    server.call = stalled
    session.time_left = lambda: 0.1
    found = await asyncio.wait_for(
        gateway.invoke("docs__lookup", {"query": "beam"}), timeout=2)
    self.assertIn("timed out", found)

  async def test_solve_offers_direct_mcp_tools_and_runs_them(self):
    class Message:
      def __init__(self, content=None, tool_calls=None):
        self.content, self.tool_calls = content, tool_calls

      def model_dump(self, exclude_none=True):
        out = {"role": "assistant"}
        if self.content is not None:
          out["content"] = self.content
        if self.tool_calls:
          out["tool_calls"] = self.tool_calls
        return out

    calls = [{
        "id": "call_1", "type": "function",
        "function": {
            "name": "docs__lookup",
            "arguments": json.dumps({"query": "beam"}),
        },
    }]
    script = [Message(tool_calls=calls), Message(content="Found it.")]
    requests = []

    async def create(**kwargs):
      sent = dict(kwargs)
      sent["messages"] = [dict(m) for m in kwargs["messages"]]
      requests.append(sent)
      message = script.pop(0)
      return SimpleNamespace(
          usage=None,
          choices=[SimpleNamespace(
              message=message,
              finish_reason="tool_calls" if message.tool_calls else "stop",
          )],
      )

    class MCPSession(LocalSession):
      async def http(self, url, method="POST", headers=None, body=b"",
                     timeout_sec=120):
        return fake.respond(json.loads(body), headers)

    fake = FakeMCP([tool_schema()])
    workdir = tempfile.mkdtemp(prefix="aikit-mcp-")
    session = MCPSession(
        "Write `output/report.md`.", workdir, timeout_sec=1200, quiet=True)
    session.mcp_servers = [{"name": "docs", "url": "http://fake/docs"}]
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
    self.assertEqual(result, "Found it.")
    self.assertEqual(len(requests), 2)
    offered = {t["function"]["name"] for t in requests[0]["tools"]}
    self.assertIn("docs__lookup", offered)
    self.assertIn("The task also offers its own tools",
                  requests[0]["messages"][0]["content"])
    self.assertEqual(fake.calls, [("lookup", {"query": "beam"})])
    self.assertIn('"query": "beam"', requests[1]["messages"][-1]["content"])

  async def test_solve_falls_back_to_catalog_when_direct_schema_is_rejected(self):
    class Message:
      def __init__(self, content=None, tool_calls=None):
        self.content, self.tool_calls = content, tool_calls

      def model_dump(self, exclude_none=True):
        out = {"role": "assistant"}
        if self.content is not None:
          out["content"] = self.content
        if self.tool_calls:
          out["tool_calls"] = self.tool_calls
        return out

    script = [
        Message(tool_calls=[{
            "id": "call_1", "type": "function",
            "function": {
                "name": "mcp_call",
                "arguments": json.dumps({
                    "tool": "docs__lookup", "arguments": {"query": "beam"},
                }),
            },
        }]),
        Message(content="Done after catalog call."),
    ]
    requests = []

    async def create(**kwargs):
      sent = dict(kwargs)
      sent["messages"] = [dict(m) for m in kwargs["messages"]]
      requests.append(sent)
      if len(requests) == 1:
        response = httpx2.Response(
            400, request=httpx2.Request("POST", "http://fake/v1/chat"))
        raise openai.BadRequestError(
            "invalid tool schema", response=response, body=None)
      message = script.pop(0)
      return SimpleNamespace(
          usage=None,
          choices=[SimpleNamespace(
              message=message,
              finish_reason="tool_calls" if message.tool_calls else "stop",
          )],
      )

    class MCPSession(LocalSession):
      async def http(self, url, method="POST", headers=None, body=b"",
                     timeout_sec=120):
        return fake.respond(json.loads(body), headers)

    fake = FakeMCP([tool_schema()])
    workdir = tempfile.mkdtemp(prefix="aikit-mcp-fallback-")
    session = MCPSession(
        "Write `output/report.md`.", workdir, timeout_sec=1200, quiet=True)
    session.mcp_servers = [{"name": "docs", "url": "http://fake/docs"}]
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
    self.assertEqual(result, "Done after catalog call.")
    self.assertEqual(len(requests), 3)
    names = [{t["function"]["name"] for t in request["tools"]}
             for request in requests]
    self.assertIn("docs__lookup", names[0])
    self.assertNotIn("docs__lookup", names[1])
    self.assertIn("mcp_call", names[1])
    self.assertIn("Call mcp_find", requests[1]["messages"][0]["content"])
    self.assertEqual(fake.calls, [("lookup", {"query": "beam"})])


  async def test_server_instructions_become_usage_guidance_in_the_prompt(self):
    fake = FakeMCP([tool_schema()], instructions="  Batch calls;   never repeat. ")
    session = FakeSession({"http://fake/docs": fake})
    gateway = serve.MCPGateway(session)
    prompt = await gateway.connect()
    self.assertEqual(gateway.guidance, "- docs: Batch calls; never repeat.")
    self.assertEqual(
        gateway.guidance_prompt(),
        serve.MCP_GUIDANCE.format(guidance=gateway.guidance))
    self.assertIn(gateway.guidance, prompt)
    self.assertIn(gateway.guidance, gateway.catalog_prompt())

  async def test_no_guidance_prompt_when_servers_publish_none(self):
    session = FakeSession({"http://fake/docs": FakeMCP([tool_schema()])})
    gateway = serve.MCPGateway(session)
    await gateway.connect()
    self.assertEqual(gateway.guidance, "")
    self.assertEqual(gateway.guidance_prompt(), "")

  async def test_guidance_budget_is_inclusive_and_drops_blocks_that_overflow(self):
    first = FakeMCP([tool_schema()], instructions="first rule")
    second = FakeMCP([tool_schema()], instructions="second rule")
    block_one = "- one: first rule"
    block_two = "- two: second rule"
    exact = len(block_one) + len(block_two)

    def gateway_for():
      session = FakeSession(
          {"http://fake/one": first, "http://fake/two": second})
      return session, serve.MCPGateway(session)

    _, fits = gateway_for()
    with mock.patch.object(serve, "SERVER_GUIDANCE_TOTAL", exact):
      await fits.connect()
    self.assertEqual(fits.guidance, f"{block_one}\n{block_two}")

    _, tight = gateway_for()
    with mock.patch.object(serve, "SERVER_GUIDANCE_TOTAL", exact - 1):
      prompt = await tight.connect()
    self.assertEqual(tight.guidance, block_one)
    self.assertNotIn(block_two, prompt)
    self.assertNotIn("second rule", prompt)

  async def test_direct_mode_limits_are_inclusive_at_the_exact_boundary(self):
    def gateway_for():
      session = FakeSession({"http://fake/docs": FakeMCP([tool_schema()])})
      return serve.MCPGateway(session)

    measured = gateway_for()
    await measured.connect()
    chars = len(json.dumps(measured.functions))
    count = len(measured.functions)

    exact = gateway_for()
    with mock.patch.object(serve, "DIRECT_MCP_CHARS", chars):
      await exact.connect()
    self.assertEqual(exact.mode, "direct")

    over = gateway_for()
    with mock.patch.object(serve, "DIRECT_MCP_CHARS", chars - 1):
      await over.connect()
    self.assertEqual(over.mode, "catalog")

    tools_exact = gateway_for()
    with mock.patch.object(serve, "MAX_TOOLS", len(serve.TOOLS) + count):
      await tools_exact.connect()
    self.assertEqual(tools_exact.mode, "direct")

    tools_over = gateway_for()
    with mock.patch.object(serve, "MAX_TOOLS", len(serve.TOOLS) + count - 1):
      await tools_over.connect()
    self.assertEqual(tools_over.mode, "catalog")


class MCPResultRenderingTests(unittest.IsolatedAsyncioTestCase):
  """MCPServer.call must render every content block kind faithfully."""

  def server_returning(self, result):
    server = serve.MCPServer(
        FakeSession({}), {"url": "http://fake/docs", "name": "docs"})

    async def call_tool(name, arguments):
      return result

    server.call_tool = call_tool
    return server

  async def test_resource_block_is_rendered_as_its_inner_resource_json(self):
    resource = {"uri": "file:///tmp/a.txt", "text": "beam data"}
    server = self.server_returning({
        "content": [{"type": "resource", "resource": resource}],
    })
    out = await server.call("lookup", {})
    self.assertEqual(out, json.dumps(resource))
    self.assertNotIn('"type": "resource"', out)

  async def test_resource_link_block_is_rendered_as_the_whole_link_item(self):
    link = {
        "type": "resource_link",
        "uri": "file:///tmp/b.txt",
        "name": "b.txt",
    }
    server = self.server_returning({"content": [link]})
    out = await server.call("lookup", {})
    self.assertEqual(out, json.dumps(link))

  async def test_unprintable_content_kind_is_described_without_none(self):
    server = self.server_returning({
        "content": [{"type": "image", "data": "aa"}, {}],
    })
    out = await server.call("lookup", {})
    self.assertEqual(
        out, "[image content not shown]\n[unknown content not shown]")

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
    self.assertEqual(
        await without_text.call("lookup", {}), '{"n": 1}')
    no_content = self.server_returning({"content": []})
    self.assertEqual(await no_content.call("lookup", {}), "(no content)")


if __name__ == "__main__":
  unittest.main()
