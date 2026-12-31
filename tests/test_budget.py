# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Verification-budget tests: gap feedback must be able to unlock extra calls."""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "not-a-real-key")

import serve  # noqa: E402
from local_session import LocalSession  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
  sys.path.insert(0, ROOT)

# Environment keys serve.py reads once, at import time. None means "unset".
SERVE_ENV_KEYS = (
    "MODEL_NAME",
    "REASONING_EFFORT",
    "SEND_REASONING_EFFORT",
    "MAX_OUTPUT_TOKENS",
)
SERVE_PROBE = "serve_import_probe"


def load_serve(env):
  """Imports serve.py fresh under `env` and returns the throwaway module.

  serve.py derives IS_DEEPSEEK, EFFORT, SEND_REASONING_EFFORT and
  MAX_OUTPUT_TOKENS from the environment exactly once, at import, so those
  derivations can only be exercised by loading the module again under a
  controlled environment. A private module name keeps the shared `serve`
  module (used by every other test) untouched, and __name__ != "__main__"
  keeps the entry point from running.
  """
  saved_env = {key: os.environ.get(key) for key in SERVE_ENV_KEYS}
  saved_module = sys.modules.get(SERVE_PROBE)
  for key in SERVE_ENV_KEYS:
    os.environ.pop(key, None)
  os.environ.update({k: v for k, v in env.items() if v is not None})
  try:
    spec = importlib.util.spec_from_file_location(
        SERVE_PROBE, os.path.join(ROOT, "serve.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[SERVE_PROBE] = module
    spec.loader.exec_module(module)
    return module
  finally:
    if saved_module is None:
      sys.modules.pop(SERVE_PROBE, None)
    else:
      sys.modules[SERVE_PROBE] = saved_module
    for key, value in saved_env.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def tool_call(command="true", call_id="call_1"):
  return {
      "id": call_id,
      "type": "function",
      "function": {
          "name": "bash",
          "arguments": json.dumps({"command": command}),
      },
  }


class FakeMessage:
  def __init__(self, content=None, tool_calls=None):
    self.content = content
    self.tool_calls = tool_calls

  def model_dump(self, exclude_none=True):
    out = {"role": "assistant"}
    if self.content is not None:
      out["content"] = self.content
    if self.tool_calls:
      out["tool_calls"] = self.tool_calls
    return out


class ScriptedCompletions:
  def __init__(self, script):
    self.script = list(script)
    self.requests = []

  async def create(self, **kwargs):
    # The loop mutates its message list in place; keep the request as sent.
    sent = dict(kwargs)
    sent["messages"] = [dict(message) for message in kwargs["messages"]]
    self.requests.append(sent)
    if not self.script:
      raise AssertionError("the loop made more model requests than scripted")
    message = self.script.pop(0)
    finish = "tool_calls" if message.tool_calls else "stop"
    return SimpleNamespace(
        usage=None,
        choices=[SimpleNamespace(message=message, finish_reason=finish)],
    )


class VerificationBudgetTests(unittest.IsolatedAsyncioTestCase):

  async def run_script(self, script, checks, calls, extra=8):
    workdir = tempfile.mkdtemp(prefix="aikit-budget-")
    session = LocalSession(
        "Write `output/report.md` with the result.",
        workdir, timeout_sec=1200, quiet=True,
    )
    completions = ScriptedCompletions(script)
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions))
    old = (
        serve.client, serve.VERIFY, serve.MAX_CALLS, serve.VERIFY_EXTRA,
        serve.VERIFY_ROUNDS, serve.MIN_INTERVAL, serve.TPM_LIMIT,
    )
    serve.client = fake_client
    serve.VERIFY = True
    serve.MAX_CALLS = calls
    serve.VERIFY_EXTRA = extra
    serve.VERIFY_ROUNDS = 3
    serve.MIN_INTERVAL = 0
    serve.TPM_LIMIT = 10 ** 9
    serve._sent.clear()
    try:
      with mock.patch.object(
          serve.verify, "check", new=mock.AsyncMock(side_effect=checks)
      ) as check:
        result = await serve.solve(session)
    finally:
      (serve.client, serve.VERIFY, serve.MAX_CALLS, serve.VERIFY_EXTRA,
       serve.VERIFY_ROUNDS, serve.MIN_INTERVAL, serve.TPM_LIMIT) = old
    return result, completions.requests, check, session

  async def test_cap_after_tool_turn_checks_unlocks_extra_and_finishes(self):
    script = [
        FakeMessage(tool_calls=[tool_call("true", "call_1")]),
        FakeMessage(tool_calls=[tool_call("true", "call_2")]),
        FakeMessage(content="All delivered."),
    ]
    checks = [
        [],  # checkpoint at call 1: clean
        ["`output/report.md` does not exist"],  # cap at call 2: gap
        [],  # after the extra call: clean
    ]
    result, requests, check, session = await self.run_script(
        script, checks, calls=2)
    self.assertEqual(result, "All delivered.")
    self.assertEqual(len(requests), 3)
    self.assertEqual(check.await_count, 3)
    follow_up = requests[2]["messages"][-1]
    self.assertEqual(follow_up["role"], "user")
    self.assertIn("Result check before finishing", follow_up["content"])
    # The first checkpoint found no gap; the cap check must still grant the
    # extra budget the model just used.
    logs = "\n".join(text for kind, text in session.events if kind == "log")
    self.assertIn("verify round 1", logs)

  async def test_checkpoint_gap_unlocks_the_extra_budget_before_the_cap(self):
    script = [
        FakeMessage(tool_calls=[tool_call("true", "call_1")]),
        FakeMessage(tool_calls=[tool_call("true", "call_2")]),
        FakeMessage(tool_calls=[tool_call("true", "call_3")]),
        FakeMessage(tool_calls=[tool_call("true", "call_4")]),
        FakeMessage(content="Fixed and delivered."),
    ]
    checks = [
        ["`output/report.md` is empty"],  # checkpoint after call 2
        [],  # final check after call 5
    ]
    result, requests, check, _ = await self.run_script(
        script, checks, calls=4, extra=3)
    self.assertEqual(result, "Fixed and delivered.")
    self.assertEqual(len(requests), 5)
    self.assertEqual(check.await_count, 2)
    checkpoint_msg = requests[2]["messages"][-1]
    self.assertEqual(checkpoint_msg["role"], "user")
    self.assertIn("Budget checkpoint", checkpoint_msg["content"])

  async def test_clean_cap_stops_without_a_response(self):
    script = [
        FakeMessage(tool_calls=[tool_call("true", "call_1")]),
        FakeMessage(tool_calls=[tool_call("true", "call_2")]),
    ]
    checks = [[], []]
    result, requests, check, _ = await self.run_script(
        script, checks, calls=2, extra=3)
    self.assertEqual(result, "")
    self.assertEqual(len(requests), 2)
    self.assertEqual(check.await_count, 2)

  async def test_final_answer_gap_unlocks_extra_calls(self):
    script = [
        FakeMessage(content="Not delivered."),
        FakeMessage(content="Done now."),
    ]
    checks = [["`output/report.md` does not exist"], []]
    result, requests, check, _ = await self.run_script(
        script, checks, calls=1, extra=1)
    self.assertEqual(result, "Done now.")
    self.assertEqual(len(requests), 2)
    self.assertEqual(check.await_count, 2)

  async def test_repeated_gaps_cannot_extend_past_the_extra_budget(self):
    script = [
        FakeMessage(tool_calls=[tool_call("true", "call_1")]),
        FakeMessage(content="Last answer."),
    ]
    checks = [
        ["`output/report.md` is missing"],  # checkpoint unlocks extra
        ["`output/report.md` is still missing"],  # final gap, no third call
    ]
    result, requests, check, _ = await self.run_script(
        script, checks, calls=1, extra=1)
    self.assertEqual(result, "Last answer.")
    self.assertEqual(len(requests), 2)
    self.assertEqual(check.await_count, 2)

  async def test_wrap_up_call_is_bounded_and_returns_partial_summary(self):
    workdir = tempfile.mkdtemp(prefix="aikit-wrapup-")
    session = LocalSession(
        "Write `output/report.md`.", workdir, timeout_sec=1200, quiet=True)
    session.time_left = lambda: 0.2  # deterministic: already inside wrap-up
    session.final_message = "partial summary"
    model_calls = []

    async def hang(**kwargs):
      model_calls.append(kwargs)
      await asyncio.sleep(30)

    saved = serve.client, serve.VERIFY, serve.MIN_INTERVAL, serve._sent
    serve.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=hang)))
    serve.VERIFY = False
    serve.MIN_INTERVAL = 0
    serve._sent.clear()
    try:
      result = await asyncio.wait_for(serve.solve(session), timeout=3)
    finally:
      serve.client, serve.VERIFY, serve.MIN_INTERVAL, serve._sent = saved
    self.assertEqual(result, "partial summary")
    self.assertEqual(len(model_calls), 1)
    logs = "\n".join(text for kind, text in session.events if kind == "log")
    self.assertIn("wrap-up model call timed out", logs)

  async def test_pace_does_not_deadlock_when_one_prompt_exceeds_tpm_limit(self):
    old_sent = serve._sent[:]
    serve._sent.clear()
    try:
      with mock.patch.object(serve, "MIN_INTERVAL", 0), \
          mock.patch.object(serve, "TPM_LIMIT", 1):
        await asyncio.wait_for(serve.pace(10 ** 9), timeout=1)
    finally:
      serve._sent[:] = old_sent

  class _Slept(Exception):
    """Stops pace() after its first wait so a test can assert on it."""

  async def run_pace(self, now, sent, est_tokens, min_interval, tpm_limit):
    """Runs pace() on a frozen clock, returning (waited, sleeps, _sent)."""
    sleeps = []

    async def fake_sleep(seconds):
      sleeps.append(seconds)
      raise self._Slept()

    saved_interval, saved_tpm = serve.MIN_INTERVAL, serve.TPM_LIMIT
    saved_sent = list(serve._sent)
    saved_asyncio, saved_time = serve.asyncio, serve.time
    serve.asyncio = SimpleNamespace(sleep=fake_sleep)
    serve.time = SimpleNamespace(time=lambda: now)
    serve.MIN_INTERVAL = min_interval
    serve.TPM_LIMIT = tpm_limit
    serve._sent[:] = [tuple(entry) for entry in sent]
    waited = False
    try:
      try:
        await serve.pace(est_tokens)
      except self._Slept:
        waited = True
    finally:
      serve.asyncio, serve.time = saved_asyncio, saved_time
      serve.MIN_INTERVAL, serve.TPM_LIMIT = saved_interval, saved_tpm
      remaining = list(serve._sent)
      serve._sent[:] = saved_sent
    return waited, sleeps, remaining

  async def test_pace_evicts_only_entries_older_than_the_window(self):
    # now-120 and now-100 leave the 60s window; now-2 stays and blocks the
    # call because it is newer than MIN_INTERVAL.
    now = 1_000_000.0
    waited, sleeps, remaining = await self.run_pace(
        now=now,
        sent=[(now - 120, 10), (now - 100, 10), (now - 2, 10)],
        est_tokens=1000,
        min_interval=4.5,
        tpm_limit=10 ** 6,
    )
    self.assertTrue(waited)
    self.assertEqual(sleeps, [1.0])
    self.assertEqual(remaining, [(now - 2, 10)])

  async def test_pace_keeps_an_entry_exactly_sixty_seconds_old(self):
    # The window eviction is strictly `> 60`: an entry aged exactly 60s still
    # counts toward the token budget, so a prompt over TPM_LIMIT must wait
    # instead of being waved through as if the window were empty.
    now = 1_000_000.0
    waited, sleeps, remaining = await self.run_pace(
        now=now,
        sent=[(now - 60, 5)],
        est_tokens=1000,
        min_interval=4.5,
        tpm_limit=100,
    )
    self.assertTrue(waited)
    self.assertEqual(sleeps, [1.0])
    self.assertEqual(remaining, [(now - 60, 5)])

  async def test_pace_measures_the_interval_from_the_newest_entry(self):
    # The newest entry (now-1) is inside MIN_INTERVAL even though the oldest
    # one (now-30) is not; only the newest timestamp may decide the wait.
    now = 1_000_000.0
    waited, sleeps, remaining = await self.run_pace(
        now=now,
        sent=[(now - 30, 1), (now - 1, 1)],
        est_tokens=100,
        min_interval=4.5,
        tpm_limit=10 ** 9,
    )
    self.assertTrue(waited)
    self.assertEqual(sleeps, [1.0])
    self.assertEqual(remaining, [(now - 30, 1), (now - 1, 1)])

  async def test_pace_treats_an_empty_window_as_an_old_enough_request(self):
    # With no logged call the last-request time is 0, not 1: at clock 2.0 the
    # 1.5s interval is already satisfied, so no wait may happen.
    waited, sleeps, remaining = await self.run_pace(
        now=2.0,
        sent=[],
        est_tokens=1,
        min_interval=1.5,
        tpm_limit=10 ** 9,
    )
    self.assertFalse(waited)
    self.assertEqual(sleeps, [])
    self.assertEqual(remaining, [])

  async def test_pace_allows_a_call_exactly_at_the_min_interval(self):
    # The interval check is `now - last >= MIN_INTERVAL`: a newest request
    # exactly MIN_INTERVAL old already satisfies it, so with token budget to
    # spare the call must go through without waiting.
    now = 1_000_000.0
    waited, sleeps, remaining = await self.run_pace(
        now=now,
        sent=[(now - 4.5, 10)],
        est_tokens=100,
        min_interval=4.5,
        tpm_limit=10 ** 6,
    )
    self.assertFalse(waited)
    self.assertEqual(sleeps, [])
    self.assertEqual(remaining, [(now - 4.5, 10)])

  async def test_pace_allows_a_prompt_that_fills_the_token_budget_exactly(self):
    # The token check is `used + est_tokens <= TPM_LIMIT`: a prompt landing
    # exactly on the limit fits and must not wait.
    now = 1_000_000.0
    waited, sleeps, _ = await self.run_pace(
        now=now,
        sent=[(now - 30, 40)],
        est_tokens=60,
        min_interval=4.5,
        tpm_limit=100,
    )
    self.assertFalse(waited)
    self.assertEqual(sleeps, [])

  async def test_pace_waits_when_the_prompt_overshoots_the_token_budget(self):
    # One token over the limit is too many: the call must wait.
    now = 1_000_000.0
    waited, sleeps, _ = await self.run_pace(
        now=now,
        sent=[(now - 30, 40)],
        est_tokens=61,
        min_interval=4.5,
        tpm_limit=100,
    )
    self.assertTrue(waited)
    self.assertEqual(sleeps, [1.0])

  async def test_recover_does_not_sleep_past_the_deadline(self):
    class DummySession:
      def __init__(self):
        self.logs = []

      def time_left(self):
        return 0.5

      async def log(self, text):
        self.logs.append(text)

    session = DummySession()
    retry = await asyncio.wait_for(
        serve.recover(session, [], RuntimeError("boom"), iter([10]), 240),
        timeout=1,
    )
    self.assertFalse(retry)
    self.assertIn("not enough time", "\n".join(session.logs))


class ServeModelConfigTests(unittest.TestCase):
  """Import-time model config must follow MODEL_NAME and the env overrides."""

  def test_is_deepseek_flag_tracks_the_model_name(self):
    self.assertTrue(load_serve({"MODEL_NAME": "deepseek-chat"}).IS_DEEPSEEK)
    self.assertFalse(load_serve({"MODEL_NAME": "gemini-helium"}).IS_DEEPSEEK)

  def test_effort_defaults_to_max_only_for_max_effort_models(self):
    self.assertEqual(load_serve({"MODEL_NAME": "claude-opus-4"}).EFFORT, "max")
    # Every max-effort marker present: `any(...)` must still answer max.
    self.assertEqual(
        load_serve({"MODEL_NAME": "claude-glm-gpt-6-deepseek-v4"}).EFFORT,
        "max",
    )
    self.assertEqual(load_serve({"MODEL_NAME": "gemini-helium"}).EFFORT, "high")

  def test_reasoning_effort_env_overrides_the_model_default(self):
    self.assertEqual(
        load_serve({
            "MODEL_NAME": "claude-opus-4",
            "REASONING_EFFORT": "low",
        }).EFFORT,
        "low",
    )
    self.assertEqual(
        load_serve({
            "MODEL_NAME": "gemini-helium",
            "REASONING_EFFORT": "low",
        }).EFFORT,
        "low",
    )

  def test_deepseek_needs_the_explicit_reasoning_effort_opt_in(self):
    self.assertFalse(
        load_serve({
            "MODEL_NAME": "deepseek-chat",
            "SEND_REASONING_EFFORT": "0",
        }).SEND_REASONING_EFFORT
    )
    self.assertTrue(
        load_serve({
            "MODEL_NAME": "deepseek-chat",
            "SEND_REASONING_EFFORT": "1",
        }).SEND_REASONING_EFFORT
    )
    # Other providers always send reasoning_effort.
    self.assertTrue(
        load_serve({
            "MODEL_NAME": "gemini-helium",
            "SEND_REASONING_EFFORT": "0",
        }).SEND_REASONING_EFFORT
    )

  def test_only_deepseek_chat_defaults_to_the_small_output_cap(self):
    self.assertEqual(
        load_serve({"MODEL_NAME": "deepseek-chat"}).MAX_OUTPUT_TOKENS, 8192)
    self.assertEqual(
        load_serve({"MODEL_NAME": "deepseek-reasoner"}).MAX_OUTPUT_TOKENS,
        32000,
    )
    self.assertEqual(
        load_serve({"MODEL_NAME": "deepseek-v4"}).MAX_OUTPUT_TOKENS, 32000)
    self.assertEqual(
        load_serve({"MODEL_NAME": "gemini-helium"}).MAX_OUTPUT_TOKENS, 32000)


if __name__ == "__main__":
  unittest.main()
