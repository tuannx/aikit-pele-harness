# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Red and blue team for pele_improve_loop.py, at the start of a round (plan) and before its commit (release).

Each team is a fresh, read-only session. It gets only the facts of the round: never what the main agent
or the other team thought. Only its short conclusions go back. They advise; the scorer, the gate and the
independent reviewer still decide. Python stdlib only.
"""
import json

MODES = ("off", "stuck", "always")
MAX_POINTS = 5
MAX_POINT_CHARS = 700
TASKS = {
    "plan": {
        "blue": "You are the BLUE TEAM. Work out how this round can succeed. Name the surviving mutants that a test of behaviour can "
                "really catch and, for each, the input and the expected result that tell it from the original. Say which ones are "
                "not worth trying. Learn from the failed rounds.",
        "red": "You are the RED TEAM. Work out how this round will fail. Look at why the earlier rounds failed and at the traps in this "
               "module and its tests: mutants that no test can tell from the original, tests that would break or be flaky, edits "
               "that the rules reject. For each trap, say how to avoid it.",
    },
    "release": {
        "blue": "You are the BLUE TEAM. Defend this change. Check its claims against the code and give the evidence that it is correct "
                "and worth merging. Do not claim anything that you did not check.",
        "red": "You are the RED TEAM. Attack this change before it is merged. Look for tests that would pass with broken code, wrong "
               "expected values, flaky or slow tests, side effects outside temporary folders, and edits that have nothing to do "
               "with the goal. For each problem, give the line and a concrete case. If you find none, return no points.",
    },
}


def parse_points(reply: str) -> list[str]:
  """The team's conclusions, cut to a fixed size. An unusable reply gives none."""
  try:
    points = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])["points"]
  except (ValueError, KeyError, TypeError, RecursionError):
    return []
  return [" ".join(p.split())[:MAX_POINT_CHARS] for p in points if isinstance(p, str) and p.strip()][:MAX_POINTS] \
      if isinstance(points, list) else []


def consult(phase: str, facts: str, ask) -> tuple[dict[str, list[str]], float]:
  """Asks both teams. `ask(prompt)` starts a new session and returns (reply, cost in USD)."""
  points, cost = {}, 0.0
  for team, task in TASKS[phase].items():
    reply, usd = ask(
        f"{task}\nYou can only read; read only what you need. Another agent does the work.\n\n{facts}\n\n"
        f"Respond ONLY with a single JSON object (no extra prose), at most {MAX_POINTS} points of 1 to 2 sentences, "
        'the most important first:\n{"points": ["..."]}')
    points[team] = parse_points(reply)
    cost += usd
  return points, cost


def as_text(points: dict[str, list[str]]) -> str:
  return "\n".join(f"  {team.upper()}: {p}" for team, ps in points.items() for p in ps)
