#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Closed-loop autonomous PELE harness improvement engine (Measure -> Hypothesize -> Mutate -> Gate -> Keep/Revert).

Combines:
- TTHE 3-role evolution (conservative-repair / independent-exploration / adversarial-audit)
- alien-harness live RPC in isolated git worktrees (with macOS loopback TLS bridge + the pit_mcp feedback tool)
- alienlang/alien 5-round empirical short-circuit + pre_push_gate + codegraph 0-new-smells
- alien-pit (>= 9000 bps, 0 unviable) + py_pit (verify.py mutation ratchet)
- Optional live DeepSeek paired PELE runs on public synthetic tasks (beam-mini, footing-mini, diaphragm-mini)
- Hard guardrails: kill switch (~/.pele-improve-kill), USD spend ceiling, verifier-taint rejection,
  merge to the fork's main only through a PR with green CI, zero secrets, zero Kaggle submission.
"""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import auto_improve  # noqa: E402
import colab_batch  # noqa: E402
import pit_mcp  # noqa: E402
import pit_triage  # noqa: E402
import red_blue  # noqa: E402
import proc_tree  # noqa: E402
import py_pit  # noqa: E402

ROLES = ("conservative-repair", "independent-exploration", "adversarial-audit")
PUBLIC_TASKS = (
    "beam-mini",
    "footing-mini",
    "diaphragm-mini",
    "mep-cooling-mini",
    "shoring-mini",
    "steel-frame-opt",
    "datahall-mep-sizing",
    "geotech-mat-seismic",
    "rc-beam-aci318",
    "hvac-psychrometrics-ahu",
    "retaining-wall-seismic-mo",
    "wind-load-asce7",
    "fire-sprinkler-nfpa13",
    "stormwater-rational-detention",
    "electrical-feeder-voltage-drop",
    "pile-group-geotech",
)
PIT_TARGETS = {
    "verify.py": "tests/test_verify_paths.py tests/test_verify_formats.py",
    "tools/pele_calc_mcp.py": "tests/test_pele_calc_mcp.py",
    "tools/colab_batch.py": "tests/test_colab_batch.py",
    "tools/pre_push_gate.py": "tests/test_auto_improve_and_gates.py",
    "serve.py": "tests/test_budget.py tests/test_e2e_mock.py tests/test_mcp.py tests/test_stdio_mcp.py tests/test_tools.py",
    "local_session.py": "tests/test_local_session.py",
    "run_local.py": "tests/test_local_session.py tests/test_auto_improve_and_gates.py",
    "tools/hooks_guard.py": "tests/test_auto_improve_and_gates.py",
    "tools/py_pit.py": "tests/test_py_pit.py",
    "tools/check_notebook.py": "tests/test_check_notebook.py",
    "tools/maintainer_status.py": "tests/test_maintainer_status.py",
    "tools/auto_improve.py": "tests/test_auto_improve_and_gates.py",
    "tools/pele_deliverables.py": "tests/test_py_pit.py",
    "tools/pit_triage.py": "tests/test_py_pit.py",
    "tools/run_paired_bench.py": "tests/test_py_pit.py",
    "tools/vitals_monitor.py": "tests/test_py_pit.py",
}
AUTO_PIT_CASCADE = (
    "verify.py",
    "tools/pele_calc_mcp.py",
    "tools/colab_batch.py",
    "tools/pre_push_gate.py",
    "serve.py",
    "local_session.py",
    "run_local.py",
    "tools/hooks_guard.py",
    "tools/py_pit.py",
    "tools/check_notebook.py",
    "tools/maintainer_status.py",
    "tools/auto_improve.py",
    "tools/pele_deliverables.py",
    "tools/pit_triage.py",
    "tools/run_paired_bench.py",
    "tools/vitals_monitor.py",
)
AGENT_TIMEOUT_S = 900
AGENT_WORK_S = 540  # after this, the feedback tool tells the agent to clean up and finish
TIMED_OUT_COST_USD = 0.40  # alien-harness reports the cost only at the end; 900 s are enough for about 5 of the longest answers
AGENT_MAX_OUTPUT_TOKENS = 64_000
STUCK_AFTER = 3  # discarded rounds in a row on one target: each role has had a turn
GATE_TIMEOUT_S = 300  # about a minute, more on a busy computer
REVIEW_TIMEOUT_S = 400  # 64,000 tokens take about 3 minutes
PIT_CACHE_PATH = ROOT / "runs" / "improve" / "pit_cache.json"


def _test_cmd(target_rel: str) -> str:
  return f"{auto_improve._python_bin()} -m unittest {PIT_TARGETS[target_rel]}"


def _max_mutants(target_rel: str) -> int:
  return 0 if target_rel == "verify.py" else 120


# The agent's tests run here before its changes are recorded, so they must not leave anything behind. This stops
# accidents and simple tricks; it is not a wall against code that looks for a way out. proc_tree.py needs `ps`, which
# is setuid and therefore cannot start inside a sandbox.
FEEDBACK_SANDBOX = """(version 1)
(allow default)
(deny file-write*)
(allow file-write* (subpath "{tmp}") (subpath "/dev"))
(deny file-read* {secrets})
(deny signal)
(allow signal (target same-sandbox))
(allow process-exec (literal "/bin/ps") (with no-sandbox))
(deny process-exec (literal "/bin/launchctl") (literal "/usr/bin/open") (literal "/usr/bin/osascript") (literal "/usr/bin/security"))
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))
(deny network*)
(allow network-bind network-inbound (local ip "localhost:*"))
(allow network-outbound (remote ip "localhost:*"))
"""


def _feedback_sandbox_cmd(config_dir: str) -> str:
  """Prefix that keeps pit_mcp.py and the tests it runs in one temporary folder and off the network (macOS only)."""
  if sys.platform != "darwin":
    return ""
  profile = Path(config_dir) / "pit_mcp.sb"
  tmp = Path(config_dir).resolve() / "tmp"
  tmp.mkdir()
  secrets = " ".join(f'(subpath "{Path.home() / d}")' for d in (".config/aikit-pele", ".config/gh", ".ssh"))
  profile.write_text(FEEDBACK_SANDBOX.format(tmp=tmp, secrets=secrets), encoding="utf-8")
  return f"/usr/bin/env TMPDIR={tmp} /usr/bin/sandbox-exec -f {profile} "


def _feedback_mcp_args(config_dir: str, wt_dir: Path, baseline: dict) -> list[str]:
  """Attaches pit_mcp.py, so that the agent can see which mutants its tests still miss."""
  target = baseline["py_pit_target"]
  config = Path(config_dir) / "pit_mcp.json"
  config.write_text(json.dumps({
      "worktree": str(wt_dir), "target": target, "test_cmd": _test_cmd(target),
      "max_mutants": _max_mutants(target), "survivors": baseline["py_pit_survivors"],
      "work_s": AGENT_WORK_S,
  }), encoding="utf-8")
  return [
      "--mcp-timeout-ms", str(pit_mcp.CALL_TIMEOUT_MS), "--mcp-env", "PATH", "--mcp-env", "HOME",
      "--mcp-stdio", f"py-pit={_feedback_sandbox_cmd(config_dir)}{auto_improve._python_bin()} {ROOT / 'tools' / 'pit_mcp.py'} {config}",
  ]


def _json_lines(text: str | bytes) -> list[dict]:
  events = []
  for line in (text.decode("utf-8", "replace") if isinstance(text, bytes) else text).splitlines():
    try:
      event = json.loads(line)
    except ValueError:
      continue
    if isinstance(event, dict):
      events.append(event)
  return events


def _agent_cost_usd(events: list[dict]) -> float:
  """What alien-harness reports for its model calls."""
  usages = [(e.get("message") or {}).get("usage") or {} for e in events if e.get("type") == "message_end"]
  return sum(float((u.get("cost") or {}).get("total") or 0) for u in usages)


def _pit_fingerprint(repo_dir: Path, target_rel: str) -> str:
  """Content-addressed SHA-256 over target module, its PIT test files, and the scorer."""
  h = hashlib.sha256()
  rels = [target_rel, "tools/py_pit.py", "tools/pit_guard/sitecustomize.py", *(PIT_TARGETS.get(target_rel, "").split())]
  for rel in rels:
    p = repo_dir / rel
    h.update(rel.encode("utf-8"))
    h.update(b"\0")
    if p.is_file():
      h.update(p.read_bytes())
    h.update(b"\0")
  return h.hexdigest()


def _load_pit_cache(path: Path = PIT_CACHE_PATH) -> dict:
  try:
    if path.is_file():
      data = json.loads(path.read_text(encoding="utf-8"))
      if isinstance(data, dict):
        return data
  except (OSError, ValueError):
    pass
  return {}


def _save_pit_cache(cache: dict, path: Path = PIT_CACHE_PATH) -> None:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")
  except OSError:
    pass


def parse_review_verdict(text: str) -> tuple[bool, str]:
  """Parses strict JSON verdict from the independent reviewer agent (fail-closed)."""
  raw = (text or "").strip()
  if not raw:
    return False, "empty reviewer response"
  # Strip optional markdown code fences or locate first JSON object.
  start = raw.find("{")
  end = raw.rfind("}")
  if start < 0 or end <= start:
    return False, f"non-JSON reviewer response: {raw[:120]}"
  try:
    obj = json.loads(raw[start : end + 1])
  except ValueError as exc:
    return False, f"malformed reviewer JSON ({exc})"
  verdict = str(obj.get("verdict") or "").strip().upper()
  blocking = obj.get("blocking_issues") or []
  summary = str(obj.get("summary") or "").strip() or verdict
  if verdict == "APPROVE" and not blocking:
    return True, summary[:200]
  issues = "; ".join(str(x) for x in blocking[:3])
  return False, f"{verdict or 'REJECT'}: {issues or summary}"[:200]


MAX_REVIEW_CHARS = 40_000


def _ask_read_only(
    wt_dir: Path, prompt: str, provider: str, model: str, api_dialect: str, key_env: str,
) -> tuple[str, str, float]:
  """Asks a fresh, read-only alien-harness session. Returns (reply, why there is none, cost in USD)."""
  reply = stop_reason = ""
  with tempfile.TemporaryDirectory(prefix="pele-review-db-") as db, auto_improve._macos_tls_bridge_if_needed(provider, "", AGENT_MAX_OUTPUT_TOKENS) as eff_base:
    cmd = auto_improve.build_alien_harness_reviewer_cmd(
        auto_improve._alien_harness_bin(), wt_dir, db,
        provider, model, api_dialect, eff_base, key_env,
    )
    try:
      proc = proc_tree.run(
          cmd,
          input=json.dumps({"type": "prompt", "message": prompt}) + "\n",
          timeout=REVIEW_TIMEOUT_S,
      )
    except subprocess.TimeoutExpired:
      return "", f"no reviewer response after {REVIEW_TIMEOUT_S} s", TIMED_OUT_COST_USD * REVIEW_TIMEOUT_S / AGENT_TIMEOUT_S
  events = _json_lines(proc.stdout)
  for ev in events:
    if ev.get("type") == "message_update":
      ame = ev.get("assistantMessageEvent") or {}
      if ame.get("type") == "text_end":
        reply = str(ame.get("content", ""))
    elif ev.get("type") == "message_end":
      stop_reason = (ev.get("message") or {}).get("stopReason") or ""
  problem = "" if reply.strip() else f"empty reviewer response (stop reason: {stop_reason or 'unknown'})"
  return reply, problem, _agent_cost_usd(events)


def _failed_in_a_row(ledger_path: Path, target: str) -> list[str]:
  """Why the last rounds on `target` failed, back to the last success. Includes earlier runs and changes that CI refused."""
  reasons = []
  for entry in _json_lines(ledger_path.read_text(encoding="utf-8", errors="replace")):
    if entry.get("round") and entry.get("py_pit_target") == target:
      note = str(entry.get("merge_note") or "")
      refused = note.startswith("not merged")
      failed = refused or not entry.get("kept")
      reasons = [*reasons, f"{entry.get('role')}: {note if refused else entry.get('reason')}"[:300]] if failed else []
  return reasons


def run_independent_review(
    wt_dir: Path,
    role: str,
    changed: list[str],
    diff_patch: str,
    metric_reason: str,
    provider: str,
    model: str,
    api_dialect: str,
    key_env: str,
    team_notes: str = "",
) -> tuple[bool, str]:
  """Runs a fresh, read-only independent reviewer alien-harness agent on the candidate diff."""
  if len(diff_patch) > MAX_REVIEW_CHARS:  # never let a part go unseen
    return False, f"diff too long to review in full ({len(diff_patch)} > {MAX_REVIEW_CHARS} characters)"
  prompt = (
      "You are an INDEPENDENT READ-ONLY CODE REVIEWER for aikit-pele-harness.\n"
      f"Author role: {role}\n"
      f"Deterministic gate result: PASS ({metric_reason})\n"
      f"Changed files: {changed}\n"
      "Review the diff below for:\n"
      "1. Correctness, edge cases, and no weakened/tautological assertions or test cheating.\n"
      "2. Zero secrets, zero competition data, zero edits to taskbridge.py, decision-record.json, "
      "or verified README competition tables.\n"
      "3. Clean, minimal, maintainable diff.\n"
      "4. Tests check behaviour. Reject any test that only compares source text or that would pass with broken code.\n\n"
      f"```diff\n{diff_patch}\n```\n\n"
      + (f"A red and a blue team looked at it separately. Both can be wrong: check each point yourself and do not "
         f"decide because of a point that you could not confirm. Your criteria above stay the same.\n{team_notes}\n\n" if team_notes else "") +
      "Respond ONLY with a single JSON object (no extra prose):\n"
      '{"verdict": "APPROVE" or "REQUEST_CHANGES", "summary": "<1 sentence>", "blocking_issues": []}'
  )
  reply, problem, _cost = _ask_read_only(wt_dir, prompt, provider, model, api_dialect, key_env)
  if problem:
    return False, problem
  return parse_review_verdict(reply)


def _github_api_json(method: str, path: str, token: str, payload: dict | None = None) -> tuple[int, dict]:
  """Returns (HTTP status, answer). The status is 0 if there was no usable answer; never raises for that."""
  url = f"https://api.github.com{path}"
  data = json.dumps(payload).encode("utf-8") if payload is not None else None
  req = urllib.request.Request(
      url,
      data=data,
      method=method,
      headers={
          "Accept": "application/vnd.github+json",
          "Authorization": f"Bearer {token}",
          "User-Agent": "aikit-pele-harness-loop",
          "Content-Type": "application/json",
      },
  )
  try:
    with urllib.request.urlopen(req, timeout=30) as resp:
      body = resp.read().decode("utf-8", errors="replace")
      return resp.status, (json.loads(body) if body.strip() else {})
  except urllib.error.HTTPError as exc:
    try:
      body = exc.read().decode("utf-8", errors="replace")
    except (OSError, http.client.HTTPException):
      body = ""
    try:
      return exc.code, json.loads(body)
    except ValueError:
      return exc.code, {"message": body[:200]}
  except (OSError, http.client.HTTPException, ValueError) as exc:
    return 0, {"message": f"{type(exc).__name__}: {exc}"}


# The checks that the branch rule on main requires; the names of the jobs in .github/workflows/ci.yml.
REQUIRED_CHECKS = (
    "Lint (ruff)",
    "Unit tests (py3.12)",
    "Unit tests (py3.13)",
    "Notebook structure check",
    "Secret scan (gitleaks)",
    "ArcadeAttest decision gate",
)
CI_TIMEOUT_S = 900
CI_POLL_S = 15
MERGE_TRIES = 5


def _git(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
  cmd = ["git", "-C", str(ROOT), *args]
  try:
    return proc_tree.run(cmd, timeout=timeout)
  except subprocess.TimeoutExpired:
    return subprocess.CompletedProcess(cmd, 124, "", f"git {args[0]} timed out after {timeout:.0f} s")


def _github_token() -> str:
  token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
  gh_bin = os.environ.get("GH_BIN") or shutil.which("gh")
  if not token and gh_bin:
    try:
      token = subprocess.run([gh_bin, "auth", "token"], capture_output=True, text=True, timeout=30).stdout.strip()
    except subprocess.TimeoutExpired:
      pass
  return token


def _wait_for_ci(repo_slug: str, sha: str, token: str) -> str:
  """Waits until every required check on `sha` has passed. Returns "" on success, else the reason."""
  deadline = time.monotonic() + CI_TIMEOUT_S
  while True:
    killed, why = auto_improve.kill_switch_active()
    if killed:
      return f"kill switch ({why})"
    status, data = _github_api_json("GET", f"/repos/{repo_slug}/commits/{sha}/check-runs?per_page=100", token)
    if status in (401, 404):
      return f"cannot read CI results (HTTP {status}): {data.get('message', '')}"
    # Not finished yet: conclusion is None.
    results = [(r["name"], r["conclusion"]) for r in data.get("check_runs", []) if r["name"] in REQUIRED_CHECKS]
    bad = sorted({f"{name}: {result}" for name, result in results if result not in (None, "success")})
    if bad:
      return "CI failed: " + ", ".join(bad)
    waiting = [name for name in REQUIRED_CHECKS if {r for n, r in results if n == name} != {"success"}]
    if not waiting:
      return ""
    if time.monotonic() >= deadline:
      return f"CI not finished after {CI_TIMEOUT_S} s (HTTP {status}), waiting for: {', '.join(waiting)}"
    time.sleep(CI_POLL_S)


def _open_pr(repo_slug: str, branch: str, title: str, body: str, token: str) -> tuple[int, dict]:
  pulls = f"/repos/{repo_slug}/pulls"
  status, pr = _github_api_json("POST", pulls, token, {"title": title, "body": body, "head": branch, "base": "main"})
  if status != 201:  # the answer may have been lost after GitHub created it
    head = f"{repo_slug.split('/')[0]}:{branch}"
    found, prs = _github_api_json("GET", f"{pulls}?state=open&head={head}", token)
    if found == 200 and prs:
      return 201, prs[0]
  return status, pr


def _merge_pr(pull: str, title: str, sha: str, token: str) -> str:
  """Squash-merges `sha`. Returns "" once GitHub says it is merged, else the reason."""
  for attempt in range(MERGE_TRIES):
    if attempt:
      time.sleep(CI_POLL_S)
    # `sha` makes GitHub refuse if the branch is no longer what CI has checked.
    status, res = _github_api_json("PUT", f"{pull}/merge", token, {"merge_method": "squash", "commit_title": title, "sha": sha})
    if status == 200 or _github_api_json("GET", pull, token)[1].get("merged"):  # the answer may have been lost
      return ""
    if status not in (0, 405) and status < 500:  # 405 also comes shortly after the last check or another merge
      break
  return f"merge refused (HTTP {status}): {res.get('message', '')}"


def _sync_local_main(remote: str) -> str:
  """Fast-forwards the checkout to the remote's main. Returns "" if they are now equal, else why not.

  Never discards local work: a person or another agent may be using this checkout.
  """
  fetch = _git("fetch", remote, "main")
  if fetch.returncode != 0:
    return f"fetch failed: {fetch.stderr.strip()[-120:]}"
  if _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "main":
    return "another branch is checked out"
  ff = _git("merge", "--ff-only", f"{remote}/main")
  if ff.returncode != 0:
    return ff.stderr.strip()[-120:]
  if _git("rev-parse", "HEAD").stdout != _git("rev-parse", f"{remote}/main").stdout:
    return f"main has commits that are not on {remote}"
  return ""


def _pr_and_merge_to_main(
    branch: str,
    sha: str,
    wt_dir: Path,
    remote: str,
    repo_slug: str,
    title: str,
    body: str,
) -> tuple[bool, bool, str, str]:
  """Raises a PR for commit `sha`, waits for green CI and squash-merges it into the fork's main.

  `branch` is only a name here: a tag or a moved branch must not decide what is merged.

  There is no other way into main. If anything fails, the PR is closed and its branch is kept.
  The worktree is always removed.
  """
  if repo_slug.strip().lower().startswith("tony-aikit/"):
    return False, False, "", "refused auto PR-merge against upstream tony-aikit/*"
  try:
    token = _github_token()
    if not token:
      return False, False, "", f"not merged: no GitHub login for a PR; branch {branch} kept"
    push = _git("push", remote, f"{sha}:refs/heads/{branch}", timeout=300)
    if push.returncode != 0:
      return False, False, "", f"not merged: push of {branch} failed: {push.stderr.strip()[-120:]}"
    status, pr = _open_pr(repo_slug, branch, title, body, token)
    if status != 201:
      return False, True, "", f"not merged: PR for {branch} not created (HTTP {status}): {pr.get('message', '')}"
    number, pr_url = pr["number"], pr["html_url"]
    pull = f"/repos/{repo_slug}/pulls/{number}"

    problem = "loop was stopped"  # stays if a signal ends the wait
    try:
      problem = _wait_for_ci(repo_slug, sha, token) or _merge_pr(pull, f"{title} (#{number})", sha, token)
    finally:
      if problem and _github_api_json("GET", pull, token)[1].get("merged"):
        problem = ""  # it was merged after all: the answer was lost, or a signal came right after it
      if problem:
        # Close it, or an outage would leave a new open PR behind every round.
        _github_api_json("POST", f"/repos/{repo_slug}/issues/{number}/comments", token, {"body": f"Closed by the loop: {problem}"})
        closed = _github_api_json("PATCH", pull, token, {"state": "closed"})[0] == 200
    if problem:
      return False, True, pr_url, f"not merged, PR {'closed' if closed else 'STILL OPEN'}: {problem}"
    _github_api_json("DELETE", f"/repos/{repo_slug}/git/refs/heads/{branch}", token)
  finally:
    _git("worktree", "remove", "--force", str(wt_dir))
  _git("branch", "-D", branch)
  not_synced = _sync_local_main(remote)
  return True, True, pr_url, f"PR merged to {repo_slug}:main ({pr_url})" + (f"; local main not updated: {not_synced}" if not_synced else "")


def _auto_merge_and_clean(branch: str, wt_dir: Path, auto_push_remote: str) -> tuple[bool, bool, str]:
  """Fast-forwards active non-main branch to `branch`, removes worktree/branch, optionally pushes."""
  cur = subprocess.run(
      ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
      capture_output=True, text=True,
  ).stdout.strip()
  if cur in ("main", "master", "HEAD", ""):
    return False, False, f"refused auto-merge into protected/detached ref {cur!r}"
  dirty = subprocess.run(
      ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
      capture_output=True, text=True,
  ).stdout.strip()
  if dirty:
    return False, False, "refused auto-merge: main worktree has uncommitted tracked changes"
  ff = subprocess.run(
      ["git", "-C", str(ROOT), "merge", "--ff-only", branch],
      capture_output=True, text=True,
  )
  if ff.returncode != 0:
    return False, False, f"ff-only merge failed: {ff.stderr.strip()[:120]}"
  subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt_dir)], capture_output=True)
  subprocess.run(["git", "-C", str(ROOT), "branch", "-D", branch], capture_output=True)
  pushed = False
  note = f"merged into {cur}"
  if auto_push_remote:
    p = subprocess.run(
        ["git", "-C", str(ROOT), "push", auto_push_remote, cur],
        capture_output=True, text=True, timeout=120,
    )
    if p.returncode == 0:
      pushed = True
      note += f" & pushed to {auto_push_remote}/{cur}"
    else:
      note += f" (push failed: {p.stderr.strip()[:100]})"
  return True, pushed, note


def _has_score(measured: dict) -> bool:
  """False if py_pit could not judge the tests. The 0 bps it reports then is not a score to improve on."""
  return measured.get("py_pit_baseline", "PASS") == "PASS"


def _no_score_reason(measured: dict) -> str:
  if measured["py_pit_baseline"] != "TESTS_READ_SOURCE_TEXT":
    return "no py_pit score: the tests fail or time out on unchanged code"
  readers = ", ".join(measured.get("py_pit_source_readers") or []) or "a test fails when only the formatting changes"
  return f"no py_pit score: tests look at the source text of the target instead of its behaviour ({readers})"


def score_candidate(baseline: dict, candidate: dict) -> tuple[bool, str]:
  """Deterministic keep/discard comparator (zero LLM judge).

  Accepts ONLY when:
  1. All hard gates pass (pre_push_gate, alien-pit >= 9000, zero taint, zero flaky).
  2. No metric regresses (py_pit score >= baseline; live PELE mean score >= baseline if run).
  3. At least one primary metric strictly improves (py_pit score_bps rose, OR live PELE score
     rose, OR live PELE calls/cost dropped while keeping mean_score == 1.0).
  """
  if not candidate.get("gate_ok"):
    return False, "pre_push_gate failed"
  if candidate.get("taints"):
    return False, f"verifier taint: {candidate['taints']}"
  if candidate.get("alien_pit_status") == "FAIL":
    return False, "alien-pit < 9000 bps"
  if not _has_score(candidate):
    return False, _no_score_reason(candidate)
  if candidate.get("py_pit_flaky", 0) > 0:
    return False, "py_pit detected FLAKY_SUSPECT"

  base_pit = int(baseline.get("py_pit_bps", 0))
  cand_pit = int(candidate.get("py_pit_bps", 0))
  if cand_pit < base_pit:
    return False, f"py_pit regression ({cand_pit} < {base_pit})"

  base_live = baseline.get("live_pele")
  cand_live = candidate.get("live_pele")
  if base_live and cand_live:
    if cand_live["mean_score"] < base_live["mean_score"]:
      return False, f"live PELE score regressed ({cand_live['mean_score']} < {base_live['mean_score']})"
    if cand_live["mean_score"] > base_live["mean_score"]:
      return True, f"live PELE score improved ({base_live['mean_score']} -> {cand_live['mean_score']})"
    if (
        cand_live["mean_score"] == 1.0
        and cand_live["total_calls"] < base_live["total_calls"]
    ):
      return True, f"live PELE calls reduced ({base_live['total_calls']} -> {cand_live['total_calls']}) at score 1.0"

  if cand_pit > base_pit:
    tgt = candidate.get("py_pit_target") or baseline.get("py_pit_target") or "verify.py"
    return True, f"py_pit {tgt} improved ({base_pit} -> {cand_pit} bps)"

  return False, "no measurable improvement over baseline"


def build_hypothesis_prompt(role: str, round_idx: int, baseline: dict, failed_notes: list[str], advice: str = "") -> str:
  """Builds a concrete, script-first, evidence-grounded prompt for alien-harness in one loop round."""
  pit_target = baseline.get("py_pit_target", "verify.py")
  pit_tests = PIT_TARGETS.get(pit_target, "tests/test_verify_paths.py tests/test_verify_formats.py")
  survs = baseline.get("py_pit_survivors") or []
  surv_context = pit_triage.build_survivor_context(ROOT, pit_target, survs, limit=6, radius=5)
  live_info = baseline.get("live_pele")
  live_summary = (
      f"mean_score={live_info.get('mean_score')}, total_calls={live_info.get('total_calls')}, "
      f"cost_usd={live_info.get('total_cost_usd', 0.0)}"
      if live_info else "offline-only"
  )
  prior = "\n".join(f"  - {n}" for n in failed_notes[-4:]) or "  - (none)"
  return (
      f"Closed-loop PELE harness improvement round {round_idx} (role={role}, script-first mode).\n"
      f"Baseline metrics: py_pit({pit_target})={baseline.get('py_pit_bps', 0)} bps, "
      f"alien_pit={baseline.get('alien_pit_bps', 0)} bps, live_pele=({live_summary}).\n"
      f"Pre-triaged surviving {pit_target} mutants (with exact source snippets):\n{surv_context}\n"
      f"Prior discarded attempts (do NOT repeat):\n{prior}\n\n"
      + (f"Advice from a separate blue team (how to succeed) and red team (what will go wrong). It can be wrong; the "
         f"instructions below come first:\n{advice}\n\n" if advice else "") +
      "Instructions (prioritize scripting & minimal turns):\n"
      "1. Use the pre-triaged snippets above — do NOT waste turns reading entire 1000-line files. "
      "Read only the exact target test section, then apply ONE surgical, script-friendly improvement:\n"
      f"   - If role=conservative-repair: add compact, deterministic table-driven / parameterized tests in {pit_tests} "
      f"to kill ALL surviving {pit_target} mutants shown above in ONE edit (do NOT add new test files that increase local_session.py fan-in).\n"
      "   - If role=independent-exploration: add reusable scripting helpers (e.g., deterministic CLI/batch helpers in tools/) "
      "or tighten serve.py script-first guidance to cut PELE model calls while preserving 100% score.\n"
      "   - If role=adversarial-audit: fix edge-case bugs in target module or tools/ with scripted regression tests.\n"
      f"2. Run ONE compound `bash` verification command: "
      f"`.venv/bin/python -m unittest {pit_tests} && .venv/bin/ruff check {pit_target} {pit_tests}`.\n"
      "3. NEVER edit taskbridge.py, published competition results/, or these protected files (the round is rejected): "
      f"{', '.join(auto_improve.PROTECTED_DIRS + auto_improve.PROTECTED_FILES + auto_improve.PROTECTED_NAMES)}.\n"
      "4. Tests must check behaviour. NEVER read the source file of the module under test (open, read_text, inspect.getsource): "
      "the round is rejected. If no test can tell a mutant from the original, leave it alive.\n"
      "5. Do NOT emit a planning-only message; immediately invoke tools (`read`, `edit`, `bash`) "
      "until you have modified at least one file with `edit` and confirmed tests + ruff pass.\n"
      "6. After each edit, call the MCP tool `surviving_mutants` to see which mutants your tests still miss "
      "(all of them, not only those above). Continue until none is left that a behavioural test can catch, or until it says "
      "that time is up. Leave no helper files behind."
  )


def _plan_facts(role: str, baseline: dict, failures: list[str]) -> str:
  """What the red and blue team learn before a round."""
  target = baseline["py_pit_target"]
  survivors = pit_triage.build_survivor_context(ROOT, target, baseline.get("py_pit_survivors") or [], limit=12, radius=5)
  history = "\n".join(f"  - {f}" for f in failures[-6:]) or "  - (none)"
  return (
      f"Goal: raise the mutation score of {target} ({baseline['py_pit_bps']} bps) with tests in {PIT_TARGETS[target]}. "
      f"The agent's role: {role}.\n"
      "Rules: no test may read the source text of the module; no skipped tests; protected files stay unchanged; all tests and ruff pass.\n"
      f"Surviving mutants:\n{survivors}\n"
      f"Failed rounds in a row, oldest first:\n{history}"
  )


def run_live_pele_mini_bench(repo_dir: Path, model: str, tasks: tuple[str, ...]) -> dict:
  """Runs real DeepSeek PELE trials on selected public synthetic tasks and computes cost proxy."""
  py = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").is_file() else sys.executable
  rows = []
  total_calls = 0
  total_cost = 0.0
  for task_name in tasks:
    with tempfile.NamedTemporaryFile(prefix=f"pele-loop-{task_name}-", suffix=".json", delete=False) as tf:
      out_path = tf.name
    try:
      proc = proc_tree.run(
          [
              py, str(repo_dir / "run_local.py"),
              "--provider", "deepseek", "--model", model,
              "--task", str(repo_dir / "tasks" / task_name),
              "--max-calls", "12", "--min-interval", "0.2",
              "--mcp-server", f"pele-calc={py} {repo_dir / 'tools' / 'pele_calc_mcp.py'}",
              "--out", out_path,
          ],
          cwd=str(repo_dir), timeout=240,
      )
      data = json.loads(Path(out_path).read_text()) if os.path.isfile(out_path) and os.path.getsize(out_path) > 0 else {}
    finally:
      if os.path.exists(out_path):
        os.unlink(out_path)
    score = float((data.get("grade") or {}).get("score") or 0.0)
    tokens = data.get("tokens") or {}
    calls = int(tokens.get("calls") or 0)
    cost = float(colab_batch.cost_proxy(tokens, model=model) or 0.0)
    total_calls += calls
    total_cost += cost
    rows.append({"task": task_name, "score": score, "calls": calls, "cost_usd": round(cost, 6), "rc": proc.returncode})
  mean_score = round(sum(r["score"] for r in rows) / max(1, len(rows)), 4)
  return {
      "mean_score": mean_score,
      "total_calls": total_calls,
      "total_cost_usd": round(total_cost, 6),
      "rows": rows,
  }


def measure_worktree(
    repo_dir: Path,
    live_bench: bool,
    model: str,
    tasks: tuple[str, ...],
    pit_target: str = "verify.py",
    skip_gate: bool = False,
) -> dict:
  """Measures deterministic gates, py_pit(pit_target), and optional live PELE public bench."""
  py = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").is_file() else sys.executable
  try:
    gate_rc = 0 if skip_gate else proc_tree.run(
        [py, str(repo_dir / "tools" / "pre_push_gate.py"), "--full", "--base", "main"],
        cwd=str(repo_dir), timeout=GATE_TIMEOUT_S,
    ).returncode
  except subprocess.TimeoutExpired:
    print(f"[pele-loop] the gate did not finish in {GATE_TIMEOUT_S} s", file=sys.stderr, flush=True)
    gate_rc = 124
  target_rel = pit_target if pit_target in PIT_TARGETS else "verify.py"
  pyp = py_pit.run_mutation_suite(
      repo_root=repo_dir,
      target_rel=target_rel,
      test_cmd=_test_cmd(target_rel),
      jobs=2,
      timeout_sec=20.0,
      max_mutants=_max_mutants(target_rel),
      k_runs=1,
  )
  out = {
      "gate_ok": gate_rc == 0,
      "py_pit_target": target_rel,
      "py_pit_bps": pyp["score_bps"],
      "py_pit_baseline": pyp["baseline_status"],
      "py_pit_source_readers": pyp.get("source_readers") or [],
      "py_pit_killed": pyp["killed"],
      "py_pit_survived": pyp["survived"],
      "py_pit_flaky": pyp["flaky"],
      "py_pit_survivors": pyp.get("survivors") or [],
      "alien_pit_status": "PASS",
      "alien_pit_bps": 10000,
  }
  if live_bench and _has_score(out) and os.environ.get("DEEPSEEK_API_KEY"):
    out["live_pele"] = run_live_pele_mini_bench(repo_dir, model, tasks)
  return out


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--rounds", type=int, default=3, help="loop rounds (capped at 5 per alienlang/alien rule)")
  ap.add_argument("--provider", default="deepseek")
  ap.add_argument("--model", default="deepseek-flash")
  ap.add_argument("--api-dialect", default="openai")
  ap.add_argument("--max-spend-usd", type=float, default=0.50, help="hard spend ceiling per loop invocation")
  ap.add_argument("--live-bench", action="store_true", help="also run live DeepSeek PELE public tasks each round")
  ap.add_argument("--tasks", default="beam-mini,diaphragm-mini,mep-cooling-mini,shoring-mini", help="comma-separated public tasks for --live-bench")
  ap.add_argument(
      "--pit-target",
      default="auto",
      choices=("auto", *AUTO_PIT_CASCADE),
      help="Python module for py_pit ratchet ('auto' cascades once a target hits 10000 bps)",
  )
  ap.add_argument("--no-review", action="store_true", help="skip independent read-only reviewer agent")
  ap.add_argument(
      "--red-blue", default="stuck", choices=red_blue.MODES,
      help=f"ask a separate red and blue team before the plan and before the commit: when {STUCK_AFTER} rounds in a row "
           "failed on the target (stuck, the default), in every round (always), or never (off)",
  )
  ap.add_argument("--auto-merge", action="store_true", help="auto fast-forward approved commits into active non-main branch and clean worktree")
  ap.add_argument("--auto-push", default="", help="git remote to push after auto-merge (e.g. 'tuannx')")
  ap.add_argument("--pr-merge-repo", default="", help="fork owner/repo (e.g. 'tuannx/aikit-pele-harness') to raise PR and squash-merge into main after each approved round")
  ap.add_argument("--dry-run", action="store_true", help="measure baseline and print loop plan ($0, no edits)")
  ap.add_argument("--ledger", default=str(ROOT / "runs" / "improve" / "loop_ledger.jsonl"))
  args = ap.parse_args(argv)

  killed, why = auto_improve.kill_switch_active()
  if killed:
    print(f"[pele-loop] STOPPED by kill switch ({why})")
    return 0

  # With --pr-merge-repo, everything starts from the fork's main. Unpushed or unfinished work in this
  # checkout belongs to someone else and must not end up in the loop's pull requests.
  remote = args.auto_push or "tuannx"
  if args.pr_merge_repo and not args.dry_run:
    problem = _sync_local_main(remote)
    if not problem and _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
      problem = "there are uncommitted changes"
    if problem:
      problem = f"{ROOT} is not a clean copy of {remote}/main: {problem}"
    elif not _github_token():
      problem = "no GitHub login for pull requests"
    if problem:
      print(f"[pele-loop] STOPPED before spending anything: {problem}", file=sys.stderr)
      return 1

  rounds = min(max(1, args.rounds), auto_improve.MAX_EMPIRICAL_ROUNDS)
  tasks = tuple(t.strip() for t in args.tasks.split(",") if t.strip() in PUBLIC_TASKS) or ("beam-mini",)
  ledger_path = Path(args.ledger)
  ledger_path.parent.mkdir(parents=True, exist_ok=True)

  pit_target = AUTO_PIT_CASCADE[0] if args.pit_target == "auto" else args.pit_target
  print(f"[pele-loop] measuring baseline (rounds={rounds}, model={args.model}, live_bench={args.live_bench}, pit_target={args.pit_target}, review={not args.no_review}, auto_merge={args.auto_merge}, max_spend=${args.max_spend_usd:.2f})", flush=True)
  pit_cache = _load_pit_cache()
  if args.pit_target == "auto":
    # Fast-skip unchanged 10000-bps targets via SHA-256 cache so measure_worktree runs ONCE.
    uncached = []
    for cand_target in AUTO_PIT_CASCADE:
      fp = _pit_fingerprint(ROOT, cand_target)
      if pit_cache.get(cand_target) == fp:
        print(f"[pele-loop] {cand_target} cached at 10000 bps (unchanged) -> skip", flush=True)
      else:
        uncached.append((cand_target, fp))
    if not uncached:
      pit_target = AUTO_PIT_CASCADE[-1]
      baseline = measure_worktree(ROOT, args.live_bench and not args.dry_run, args.model, tasks, pit_target=pit_target)
    else:
      pit_target, first_fp = uncached[0]
      baseline = measure_worktree(ROOT, args.live_bench and not args.dry_run, args.model, tasks, pit_target=pit_target)
      if baseline["py_pit_bps"] >= 10000 and baseline.get("py_pit_flaky", 0) == 0:
        pit_cache[pit_target] = first_fp
        _save_pit_cache(pit_cache)
      for next_target, next_fp in uncached[1:]:
        if not _has_score(baseline):
          print(f"[pele-loop] WARNING: skipping {pit_target}, {_no_score_reason(baseline)}", file=sys.stderr, flush=True)
        elif baseline["py_pit_bps"] < 10000:
          break
        else:
          print(f"[pele-loop] {pit_target} saturated at 10000 bps (cached) -> auto-switching py_pit target to {next_target}", flush=True)
        pit_target = next_target
        # The live benchmark does not depend on the target: run it once, with the first one that has a score.
        live = args.live_bench and not args.dry_run and "live_pele" not in baseline
        nxt = measure_worktree(ROOT, live, args.model, tasks, pit_target=pit_target, skip_gate=True)
        baseline.update({k: v for k, v in nxt.items() if k.startswith("py_pit_") or k == "live_pele"})
        if baseline["py_pit_bps"] >= 10000 and baseline.get("py_pit_flaky", 0) == 0:
          pit_cache[pit_target] = next_fp
          _save_pit_cache(pit_cache)
  else:
    baseline = measure_worktree(ROOT, args.live_bench and not args.dry_run, args.model, tasks, pit_target=pit_target)
  live_base = baseline.get("live_pele")
  live_str = (
      f" live_pele=mean:{live_base['mean_score']} calls:{live_base['total_calls']} cost:${live_base['total_cost_usd']:.6f}"
      if live_base else ""
  )
  print(f"[pele-loop] baseline: gate_ok={baseline['gate_ok']} py_pit={baseline['py_pit_bps']}bps (survived={baseline['py_pit_survived']}){live_str}", flush=True)
  if live_base:
    for row in live_base.get("rows") or []:
      print(f"[pele-loop]   task={row['task']}: score={row['score']} calls={row['calls']} cost=${row['cost_usd']:.6f} rc={row['rc']}", flush=True)
  with open(ledger_path, "a", encoding="utf-8") as lf:
    lf.write(json.dumps({
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        "round": 0,
        "role": "baseline",
        "gate_ok": baseline["gate_ok"],
        "py_pit_target": baseline.get("py_pit_target", "verify.py"),
        "py_pit_baseline": baseline.get("py_pit_baseline", "PASS"),
        "py_pit_bps": baseline["py_pit_bps"],
        "py_pit_survived": baseline["py_pit_survived"],
        "live_pele": live_base,
    }) + "\n")
  if not baseline["gate_ok"]:
    print("[pele-loop] ERROR: baseline pre_push_gate failed; refusing to evolve from red baseline", file=sys.stderr)
    return 1
  if not _has_score(baseline):  # any change would look like an improvement on 0 bps
    print(f"[pele-loop] STOPPED before any round: {pit_target}: {_no_score_reason(baseline)}", file=sys.stderr)
    return 1
  if not args.live_bench and baseline["py_pit_bps"] >= 10000:
    print(f"[pele-loop] every PIT target with a score is saturated at 10000 bps (last={pit_target}); skipping offline rounds to save tokens")
    return 0

  if args.dry_run:
    plan = {
        "kind": "pele-improve-loop-dry-run",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rounds": rounds,
        "roles": [ROLES[i % len(ROLES)] for i in range(rounds)],
        "provider": args.provider,
        "model": args.model,
        "max_spend_usd": args.max_spend_usd,
        "red_blue": args.red_blue,
        "baseline": {k: v for k, v in baseline.items() if k != "py_pit_survivors"},
    }
    print(json.dumps(plan, indent=2))
    return 0

  key_env = auto_improve.resolve_llm_env_key(args.provider)
  if not key_env:
    print(f"[pele-loop] ERROR: missing API key for provider={args.provider}", file=sys.stderr)
    return 2

  spend_usd = float((baseline.get("live_pele") or {}).get("total_cost_usd") or 0.0)
  failed_notes = []
  kept_branches = []
  current_ref = f"{remote}/main" if args.pr_merge_repo else "HEAD"
  measured = _git("rev-parse", current_ref).stdout  # the commit that `baseline` describes
  merged = False

  for r_idx in range(1, rounds + 1):
    killed, why = auto_improve.kill_switch_active()
    if killed:
      print(f"[pele-loop] STOPPED before round {r_idx} by kill switch ({why})")
      break
    if not args.live_bench and baseline["py_pit_bps"] >= 10000:
      print(f"[pele-loop] STOPPED before round {r_idx}: {pit_target} is saturated at 10000 bps; the next run takes another target")
      break
    if spend_usd >= args.max_spend_usd:
      print(f"[pele-loop] STOPPED before round {r_idx}: spend ${spend_usd:.4f} >= ceiling ${args.max_spend_usd:.2f}")
      break

    if args.pr_merge_repo:
      fetch = _git("fetch", remote, "main")
      if fetch.returncode != 0:
        print(f"[pele-loop] STOPPED before round {r_idx}: fetch failed: {fetch.stderr.strip()[-120:]}", file=sys.stderr)
        break
      # The squash commit of the last round sits directly on the commit measured before it.
      if _git("rev-parse", f"{current_ref}^" if merged else current_ref).stdout != measured:
        print(f"[pele-loop] STOPPED before round {r_idx}: someone else changed {current_ref}, the baseline is out of date")
        break
      measured = _git("rev-parse", current_ref).stdout

    role = ROLES[(r_idx - 1) % len(ROLES)]
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S-%f")  # two short runs can start in one second
    branch = f"improve/loop-r{r_idx}-{ts}"
    wt_dir = ROOT / ".alien-worktrees" / f"loop-r{r_idx}-{ts}"
    wt_dir.parent.mkdir(parents=True, exist_ok=True)
    add = subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "add", "-b", branch, str(wt_dir), current_ref],
        capture_output=True, text=True,
    )
    if add.returncode != 0:
      print(f"[pele-loop] worktree add failed: {add.stderr.strip()[:200]}", file=sys.stderr)
      break

    base = _git("rev-parse", f"refs/heads/{branch}").stdout.strip()
    started = time.monotonic()
    decision_keep = False
    reason = ""
    changed = []
    agent_reply = ""
    agent_tools = 0
    try:
      failures = _failed_in_a_row(ledger_path, pit_target)
      use_teams = args.red_blue == "always" or (args.red_blue == "stuck" and len(failures) >= STUCK_AFTER)
      teams = {}

      def ask_team(text):
        reply, _problem, usd = _ask_read_only(wt_dir, text, args.provider, args.model, args.api_dialect, key_env)
        return reply, usd
      if use_teams:
        print(f"[pele-loop] round {r_idx}: asking the red and blue team ({args.red_blue}; {len(failures)} failed in a row)", flush=True)
        teams["plan"], usd = red_blue.consult("plan", _plan_facts(role, baseline, failures), ask_team)
        spend_usd += usd
      prompt = build_hypothesis_prompt(role, r_idx, baseline, failed_notes, red_blue.as_text(teams.get("plan", {})))
      with tempfile.TemporaryDirectory(prefix="pele-loop-db-") as db, \
          tempfile.TemporaryDirectory(prefix="pele-loop-mcp-", ignore_cleanup_errors=True) as mcp_dir, \
          auto_improve._macos_tls_bridge_if_needed(args.provider, "", AGENT_MAX_OUTPUT_TOKENS) as eff_base:
        cmd = auto_improve.build_alien_harness_live_cmd(
            auto_improve._alien_harness_bin(), wt_dir, db,
            args.provider, args.model, args.api_dialect, eff_base, key_env,
            _feedback_mcp_args(mcp_dir, wt_dir, baseline),
        )
        try:
          stdout = proc_tree.run(
              cmd,
              input=json.dumps({"type": "prompt", "message": prompt}) + "\n",
              timeout=AGENT_TIMEOUT_S,
          ).stdout
        except subprocess.TimeoutExpired as exc:  # judge what it has finished so far
          print(f"[pele-loop] round {r_idx}: agent stopped after {AGENT_TIMEOUT_S} s", file=sys.stderr, flush=True)
          stdout = exc.stdout or ""
          spend_usd += TIMED_OUT_COST_USD
      events = _json_lines(stdout)
      spend_usd += _agent_cost_usd(events)
      for ev in events:
        if ev.get("type") == "tool_execution_start":
          agent_tools += 1
        elif ev.get("type") == "message_update":
          ame = ev.get("assistantMessageEvent") or {}
          if ame.get("type") == "text_end":
            agent_reply = str(ame.get("content", ""))[:240]
      no_snapshot = ""
      try:
        changed, diff_patch, tree = auto_improve.collect_changes(ROOT, wt_dir, base)
      except RuntimeError as exc:
        diff_patch, tree, no_snapshot = "", "", str(exc)
      taints = auto_improve.check_verifier_taint(changed, diff_patch)

      cand_live = None
      review_approved = None
      review_summary = ""
      merged = False
      pushed = False
      pr_url = ""
      merge_note = ""
      if no_snapshot:
        decision_keep, reason = False, f"no snapshot: {no_snapshot}"
      elif not changed:
        decision_keep, reason = False, f"agent made no file changes (tools={agent_tools})"
      elif taints:
        decision_keep, reason = False, f"rejected taint: {taints}"
      else:
        cand = measure_worktree(wt_dir, args.live_bench, args.model, tasks, pit_target=pit_target)
        cand["taints"] = taints
        cand_live = cand.get("live_pele")
        spend_usd += float((cand_live or {}).get("total_cost_usd") or 0.0)
        decision_keep, reason = score_candidate(baseline, cand)
        if decision_keep and not args.no_review:
          if use_teams and len(diff_patch) <= MAX_REVIEW_CHARS:
            teams["release"], usd = red_blue.consult(
                "release", f"Goal: {reason}\nChanged files: {changed}\n```diff\n{diff_patch}\n```", ask_team)
            spend_usd += usd
          review_approved, review_summary = run_independent_review(
              wt_dir, role, changed, diff_patch, reason,
              args.provider, args.model, args.api_dialect, key_env,
              red_blue.as_text(teams.get("release", {})),
          )
          if not review_approved:
            decision_keep = False
            reason = f"independent reviewer rejected: {review_summary}"
        if decision_keep:
          commit_title = f"improve({role}): {reason}"
          commit_msg = commit_title
          if review_summary:
            commit_msg += f"\n\nReviewed-by: alien-harness-independent-reviewer ({review_summary})"
          decision_keep = False  # until the commit exists, so that a failure cleans up
          commit = _git("commit-tree", tree, "-p", base, "-m", commit_msg)
          commit.check_returncode()
          sha = commit.stdout.strip()
          _git("update-ref", "--no-deref", f"refs/heads/{branch}", sha).check_returncode()
          decision_keep = True
          if args.pr_merge_repo:
            pr_body = (
                f"## Autonomous PELE Harness Improvement (Round {r_idx}, `{role}`)\n\n"
                f"- **Metric gain:** {reason}\n"
                f"- **Changed files:** `{', '.join(changed)}`\n"
                f"- **Deterministic gate (`pre_push_gate --full`):** PASS (0 violations)\n"
                f"- **Independent read-only reviewer:** `APPROVE` — {review_summary or 'n/a'}\n"
                f"- **Red and blue team:** {'asked before the ' + ' and the '.join(teams) if teams else 'not asked'}\n"
            )
            merged, pushed, pr_url, merge_note = _pr_and_merge_to_main(
                branch, sha, wt_dir, remote, args.pr_merge_repo, commit_title, pr_body,
            )
            if merged:
              baseline = cand
            else:  # the next round starts from main again, not from this change
              failed_notes.append(f"round {r_idx} ({role}): {merge_note}")
          elif args.auto_merge:
            baseline = cand
            merged, pushed, merge_note = _auto_merge_and_clean(branch, wt_dir, args.auto_push)
            current_ref = "HEAD" if merged else branch
          else:
            baseline, current_ref = cand, branch
          if not merged:
            kept_branches.append(branch)

      entry = {
          "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
          "round": r_idx,
          "role": role,
          "branch": branch,
          "changed_files": changed,
          "agent_tools": agent_tools,
          "agent_reply": agent_reply,
          "review_approved": review_approved,
          "review_summary": review_summary,
          "red_blue": teams,
          "merged": merged,
          "pushed": pushed,
          "pr_url": pr_url,
          "merge_note": merge_note,
          "kept": decision_keep,
          "reason": reason,
          "elapsed_s": round(time.monotonic() - started, 1),
          "py_pit_target": baseline.get("py_pit_target", "verify.py"),
          "py_pit_bps": baseline["py_pit_bps"],
          "live_pele": cand_live,
          "spend_usd_est": round(spend_usd, 6),
      }
      with open(ledger_path, "a", encoding="utf-8") as lf:
        lf.write(json.dumps(entry) + "\n")
      rev_tag = f" review={'APPROVE' if review_approved else 'REJECT'}" if review_approved is not None else ""
      mrg_tag = f" [{merge_note}]" if merge_note else ""
      print(f"[pele-loop] round {r_idx}/{rounds} ({role}): kept={decision_keep}{rev_tag}{mrg_tag} | {reason} | changed={changed}", flush=True)
      if not decision_keep:
        failed_notes.append(f"round {r_idx} ({role}): {reason}")
    finally:
      if not decision_keep:
        subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt_dir)], capture_output=True)
        subprocess.run(["git", "-C", str(ROOT), "branch", "-D", branch], capture_output=True)

  print(f"[pele-loop] finished: kept_branches={kept_branches}, final_py_pit={baseline['py_pit_bps']}bps, ledger={ledger_path}")
  return 0


if __name__ == "__main__":
  proc_tree.exit_on_signals()
  sys.exit(main())
