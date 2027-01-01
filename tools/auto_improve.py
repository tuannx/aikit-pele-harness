#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Local autonomous self-improvement workflow for aikit-pele-harness.

Unifies:
  1. alien-harness (v0.8.0+wave2+codegraph): /graph audit, /skills, /hooks, /principles,
     isolated git worktrees, and opt-in live RPC improvement turns.
  2. alienlang/alien workflow gates: tiered 3/2/1 path classification, Big-O/AST hygiene,
     secret & competition-data exclusion, directory density <= 50, 5-round short-circuit.
  3. TTHE 3-role fixed-branch proposer topology: conservative-repair, independent-exploration,
     and adversarial-audit ranked by I*C/E.
  4. vACT + alien-pit + py_pit + pit-flaky-mcp: deterministic mutation ratchets & K-run
     flaky-test stability classification (zero LLM judge in verdicts).
  5. oss-maintainer-agent + herdr-jev guardrails: dry-run ($0) default, kill switch
     (~/.pele-improve-kill or PELE_IMPROVE_KILL=1), verifier-taint blocking, rate cap,
     zero auto-merge to main, zero secrets, zero Kaggle submission.
"""
import argparse
import contextlib
import datetime as dt
import http.client
import importlib.util
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
SCRATCH = HOME / ".gemini" / "antigravity" / "scratch"
DEFAULT_ALIEN_DIR = SCRATCH / "alienlang" / "alien"
DEFAULT_ALIEN_SCI_DIR = SCRATCH / "alienlang" / "alien-sci"
DEFAULT_PIT_FLAKY_MCP = SCRATCH / "pit-flaky-mcp" / "src" / "server.py"
MAX_EMPIRICAL_ROUNDS = 5  # alienlang/alien 5-round empirical short-circuit rule

sys.path.insert(0, str(ROOT / "tools"))
import pele_calc_mcp  # noqa: E402
import pre_push_gate  # noqa: E402
import proc_tree  # noqa: E402
import py_pit  # noqa: E402


def kill_switch_active() -> tuple[bool, str]:
  """Mirrors oss-maintainer-agent kill switch: ~/.pele-improve-kill or PELE_IMPROVE_KILL."""
  env_val = os.environ.get("PELE_IMPROVE_KILL", "").strip().lower()
  if env_val in ("1", "true", "yes"):
    return True, f"PELE_IMPROVE_KILL={env_val}"
  kill_file = Path(os.environ.get("PELE_IMPROVE_KILL_FILE") or (HOME / ".pele-improve-kill"))
  if kill_file.exists():
    return True, f"kill file exists: {kill_file}"
  return False, ""


# What decides whether a change passes, or tells the reviewer what to do: the agents that write
# changes must not edit it.
PROTECTED_DIRS = (".github/", ".githooks/", ".arcade-attest/", ".alien-harness/", ".agents/", "tools/pit_guard/")
PROTECTED_FILES = ("tools/auto_improve.py", "tools/pele_improve_loop.py", "tools/pit_mcp.py", "tools/red_blue.py", ".alien-harness.sexp")
PROTECTED_NAMES = (
    "AGENTS.md", "ruff.toml", ".ruff.toml", "pyproject.toml", ".gitleaks.toml", ".gitleaksignore", ".gitattributes",
)


def collect_changes(repo: Path, wt_dir: Path, base: str) -> tuple[list[str], str, str]:
  """Takes a snapshot of `repo`'s worktree `wt_dir`, compared with commit `base`.

  Returns (changed paths, patch, tree id).

  Covers new files, and whatever the agent staged or committed itself. Commit the tree, not the
  worktree: anything that changes after this call, for example while tests run, has not been checked.
  Raises RuntimeError if there is no reliable snapshot.
  """
  env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

  def git(*args: str) -> str:
    try:
      out = subprocess.run(["git", *args], cwd=wt_dir, env=env, capture_output=True)
    except OSError as exc:  # the worktree is gone
      raise RuntimeError(str(exc)) from exc
    if out.returncode != 0:
      raise RuntimeError(f"git {args[0]}: {out.stderr.decode(errors='replace').strip()[-200:]}")
    return out.stdout.decode(errors="replace")  # not text=True, which would turn a lone CR into a new line

  if wt_dir.is_symlink():
    raise RuntimeError("the worktree was replaced by a link")
  with tempfile.TemporaryDirectory(prefix="pele-snapshot-") as tmp:
    # Name the repository. If the agent removed the worktree's .git, git would otherwise find the
    # checkout around it and take the files there. A new index ignores all flags set in the old one.
    common = git("-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    env.update(GIT_DIR=common, GIT_WORK_TREE=str(wt_dir), GIT_INDEX_FILE=os.path.join(tmp, "index"), GIT_NO_REPLACE_OBJECTS="1")
    git("read-tree", base)
    git("add", "-A")
    tree = git("write-tree").strip()
    # No renames: the old path must be listed too. --text: nothing may hide as "Binary files differ".
    diff = ("diff-tree", "-r", "--no-renames", "--no-ext-diff", "--no-textconv", "--text", "--no-color", "--ignore-submodules=none")
    raw = git(*diff, "--raw", "-z", base, tree).split("\0")
    if any(entry.split(" ")[1] == "160000" for entry in raw[:-1:2]):
      raise RuntimeError("a nested git repository, whose content cannot be reviewed")
    return raw[1::2], git(*diff, "-p", base, tree), tree


def check_verifier_taint(changed_paths: list[str], diff_text: str = "") -> list[str]:
  """Mirrors herdr-jev verifier-taint guardrail: blocks test/verifier weakening."""
  taints = []
  for p in changed_paths:
    if p == "taskbridge.py":
      taints.append("taint: modified upstream sponsor file taskbridge.py")
    if p.startswith(PROTECTED_DIRS) or p in PROTECTED_FILES or p.rsplit("/", 1)[-1] in PROTECTED_NAMES:
      taints.append(f"taint: edited protected file {p}")
    if p.startswith("results/") and p.endswith(".json"):
      taints.append(f"taint: modified published competition evidence {p} without measured run")
  if diff_text:
    if re.search(r"^\+.*@unittest\.skip", diff_text, re.M):
      taints.append("taint: added @unittest.skip in candidate diff")
    if re.search(r"^\+.*(\binspect\.getsource|\b(__file__|(ROOT|REPO)\b.*\.py)\b.*\.read_(text|bytes)\()", diff_text, re.M):
      taints.append("taint: added a check of source text instead of behaviour")
    if re.search(r"^\+.*PIT_MIN_SCORE\s*\??=\s*[0-8]\d{3}\b", diff_text, re.M):
      taints.append("taint: lowered PIT_MIN_SCORE below 9000 bps")
  return taints


def _python_bin() -> str:
  venv_py = ROOT / ".venv" / "bin" / "python"
  return str(venv_py) if venv_py.is_file() else sys.executable


def _alien_harness_bin() -> str:
  return (
      os.environ.get("ALIEN_HARNESS_BIN")
      or shutil.which("alien-harness")
      or str(HOME / ".local" / "bin" / "alien-harness")
  )


def _alien_pit_bin() -> str:
  return (
      os.environ.get("ALIEN_PIT_BIN")
      or shutil.which("alien-pit")
      or str(HOME / ".local" / "bin" / "alien-pit")
  )


def _run_alien_harness_rpc(commands: list[str], trust_repo_hooks: bool = False) -> dict:
  ah = _alien_harness_bin()
  if not os.path.isfile(ah) or not os.access(ah, os.X_OK):
    return {"available": False, "error": f"alien-harness not found at {ah}"}
  payload = "".join(json.dumps({"type": "prompt", "message": c}) + "\n" for c in commands)
  with tempfile.TemporaryDirectory(prefix="pele-ah-rpc-") as db:
    cmd = [ah, "--mode", "rpc", "--workspace", str(ROOT), "--db", db]
    if trust_repo_hooks:
      cmd.append("--trust-repo-hooks")
    proc = proc_tree.run(cmd, input=payload, timeout=45)
  replies = []
  for line in proc.stdout.splitlines():
    try:
      ev = json.loads(line)
    except ValueError:
      continue
    if ev.get("type") == "message_update":
      ame = ev.get("assistantMessageEvent") or {}
      if ame.get("type") == "text_end":
        replies.append(ame.get("content", ""))
  return {
      "available": True,
      "binary": ah,
      "returncode": proc.returncode,
      "replies": dict(zip(commands, replies)),
  }


def probe_ecosystem_harnesses() -> dict:
  """Discovers local sibling harnesses & scientific libraries for the workflow."""
  entries = {
      "alien": DEFAULT_ALIEN_DIR,
      "alien-harness": SCRATCH / "alienlang" / "alien-harness",
      "alien-sci": DEFAULT_ALIEN_SCI_DIR,
      "alien-pit": SCRATCH / "alien-pit",
      "pit-flaky-mcp": SCRATCH / "pit-flaky-mcp",
      "TTHE": SCRATCH / "TTHE",
      "vACT": SCRATCH / "vACT",
      "oss-maintainer-agent": SCRATCH / "oss-maintainer-agent",
      "herdr-jev": SCRATCH / "herdr-jev",
  }
  out = {}
  for name, path in entries.items():
    exists = path.is_dir()
    sha = None
    if exists:
      r = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
      if r.returncode == 0:
        sha = r.stdout.strip()
    out[name] = {"present": exists, "path": str(path), "head": sha}
  return out


def run_synthetic_public_benchmark() -> dict:
  """Runs all 3 public synthetic PELE tasks deterministically via pele_calc_mcp ($0, zero gated data)."""
  tasks = {}
  # 1. beam-mini
  with tempfile.TemporaryDirectory(prefix="pele-pub-beam-") as wd:
    d = json.load(open(ROOT / "tasks" / "beam-mini" / "data" / "beam.json"))
    calc = pele_calc_mcp.eng_beam_simply_supported(d)
    os.makedirs(os.path.join(wd, "output"), exist_ok=True)
    res_keys = [
        "reaction_left_kN", "reaction_right_kN", "max_moment_kNm",
        "max_moment_position_m", "max_deflection_mm", "deflection_ok",
    ]
    json.dump({k: calc[k] for k in res_keys}, open(os.path.join(wd, "output", "results.json"), "w"), indent=2)
    open(os.path.join(wd, "output", "report.md"), "w").write(
        "# Beam Check (pele_calc_mcp)\n\n"
        "Method: exact statics, piecewise zero-shear moment, dual-method closed-form + double-integration deflection.\n"
        + json.dumps({k: calc[k] for k in res_keys}, indent=2)
        + "\n\nConclusion: serviceability check evaluated against span/360.\n"
    )
    tasks["beam-mini"] = _grade_task("beam-mini", wd)

  # 2. footing-mini
  with tempfile.TemporaryDirectory(prefix="pele-pub-footing-") as wd:
    d = json.load(open(ROOT / "tasks" / "footing-mini" / "data" / "footing.json"))
    s = d["soil"]
    q_app = d["column_load_kN"] / (d["width_B_m"] * d["length_L_m"])
    b = pele_calc_mcp.eng_geotech_bearing({
        "cohesion_kPa": s["cohesion_kPa"], "friction_angle_deg": s["friction_angle_deg"],
        "unit_weight_kN_m3": s["unit_weight_kN_m3"], "depth_m": d["depth_m"],
        "width_B_m": d["width_B_m"], "length_L_m": d["length_L_m"],
        "shape": "square", "method": "vesic", "fs": d["required_fs_bearing"],
    })
    st = pele_calc_mcp.eng_footing_settlement({
        "net_pressure_kPa": q_app, "width_B_m": d["width_B_m"],
        "poisson_ratio": s["poisson_ratio"], "influence_factor_Is": s["influence_factor_Is"],
        "elastic_modulus_Es_kPa": s["elastic_modulus_Es_kPa"],
        "clay_layers": [d["clay_layer"]], "allowable_settlement_mm": d["allowable_settlement_mm"],
    })
    payload = {
        "q_applied_kPa": q_app,
        "q_ultimate_kPa": b["q_ultimate_kPa"],
        "q_allowable_kPa": b["q_allowable_kPa"],
        "elastic_settlement_mm": st["elastic_settlement_mm"],
        "consolidation_settlement_mm": st["consolidation_settlement_mm"],
        "total_settlement_mm": st["total_settlement_mm"],
        "bearing_ok": q_app <= b["q_allowable_kPa"],
        "settlement_ok": st["settlement_ok"],
    }
    os.makedirs(os.path.join(wd, "output"), exist_ok=True)
    json.dump(payload, open(os.path.join(wd, "output", "results.json"), "w"), indent=2)
    open(os.path.join(wd, "output", "report.md"), "w").write(
        "# Geotechnical Footing Memo (pele_calc_mcp)\n\n"
        "Method: Vesic square bearing capacity + elastic and 1D NC clay consolidation settlement.\n"
        + json.dumps(payload, indent=2) + "\n\nConclusion: bearing and settlement limits audited.\n"
    )
    tasks["footing-mini"] = _grade_task("footing-mini", wd)

  # 3. diaphragm-mini
  with tempfile.TemporaryDirectory(prefix="pele-pub-diaph-") as wd:
    d = json.load(open(ROOT / "tasks" / "diaphragm-mini" / "data" / "diaphragm.json"))
    se = pele_calc_mcp.eng_seismic_elf(d["seismic"])
    dp = pele_calc_mcp.eng_diaphragm_lateral({
        "span_L_m": d["span_L_m"], "depth_B_m": d["depth_B_m"], "total_shear_kN": se["base_shear_kN"],
    })
    payload = {
        "Cs_governing": se["Cs_governing"],
        "base_shear_kN": se["base_shear_kN"],
        "end_reaction_shear_kN": dp["end_reaction_shear_kN"],
        "unit_shear_kN_per_m": dp["unit_shear_kN_per_m"],
        "max_diaphragm_moment_kNm": dp["max_diaphragm_moment_kNm"],
        "chord_force_kN": dp["chord_force_kN"],
        "shear_ok": dp["unit_shear_kN_per_m"] <= d["allowable_unit_shear_kN_per_m"],
    }
    os.makedirs(os.path.join(wd, "output"), exist_ok=True)
    json.dump(payload, open(os.path.join(wd, "output", "results.json"), "w"), indent=2)
    open(os.path.join(wd, "output", "report.md"), "w").write(
        "# Lateral Diaphragm Memo (pele_calc_mcp)\n\n"
        "Method: ASCE 7 ELF base shear + flexible diaphragm unit shear and chord force.\n"
        + json.dumps(payload, indent=2) + "\n\nConclusion: roof diaphragm unit shear checked against capacity.\n"
    )
    tasks["diaphragm-mini"] = _grade_task("diaphragm-mini", wd)

  scores = [t["score"] for t in tasks.values()]
  return {
      "label": "synthetic public tasks only (zero competition dev data; not averaged into README 8-task table)",
      "tasks": tasks,
      "mean_score": round(sum(scores) / len(scores), 4),
      "all_perfect": all(s == 1.0 for s in scores),
  }


def _grade_task(task_name: str, workdir: str) -> dict:
  grader_path = ROOT / "tasks" / task_name / "grader.py"
  spec = importlib.util.spec_from_file_location(f"grader_{task_name}", grader_path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod.grade(workdir)


def run_alien_pit_gate(min_score: int = 9000) -> dict:
  pit_bin = _alien_pit_bin()
  alien_dir = Path(os.environ.get("ALIEN_DIR") or DEFAULT_ALIEN_DIR)
  alien_bin = alien_dir / "build" / "alien"
  if not (os.path.isfile(pit_bin) and alien_bin.is_file()):
    return {"status": "SKIP", "reason": "alien-pit or alien binary unavailable"}
  out_json = ROOT / "build" / "pit_pele_eng_report.json"
  out_md = ROOT / "build" / "pit_pele_eng_report.md"
  out_json.parent.mkdir(parents=True, exist_ok=True)
  cmd = [
      pit_bin, "run",
      "--target", "alien/pele_eng_kernel.aln",
      "--jobs", "8",
      "--stage-dir", ".",
      "--stage-exclude", ".git,.venv,runs,artifacts,build,.alien-worktrees,results/records",
      "--min-score", str(min_score),
      "--build-cmd",
      f"mkdir -p build && {alien_bin} --no-cache --strict-types --lib-dir alien "
      f"--lib-dir {alien_dir / 'lib'} --file alien/pit_pele_eng_test.aln --link-exe build/pit-pele-eng-test",
      "--test-cmd", "./build/pit-pele-eng-test",
      "--json", str(out_json),
      "--md", str(out_md),
  ]
  proc = proc_tree.run(cmd, cwd=str(ROOT), timeout=180)
  report = json.loads(out_json.read_text()) if out_json.is_file() else {}
  return {
      "status": "PASS" if proc.returncode == 0 else "FAIL",
      "returncode": proc.returncode,
      "summary": report.get("summary") or report,
  }


def run_py_pit_gate(target: str = "verify.py", k_runs: int = 1, max_mutants: int = 0) -> dict:
  py = _python_bin()
  test_cmd = f"{py} -m unittest tests/test_verify_paths.py tests/test_verify_formats.py"
  return py_pit.run_mutation_suite(
      repo_root=ROOT,
      target_rel=target,
      test_cmd=test_cmd,
      jobs=4,
      timeout_sec=20.0,
      max_mutants=max_mutants,
      k_runs=k_runs,
  )


def build_tthe_proposals(audit: dict) -> list[dict]:
  """TTHE 3-role fixed-branch proposer backlog ranked by I*C/E (zero LLM calls)."""
  proposals = []
  py_surv = audit.get("py_pit_verify", {}).get("survivors") or []
  if py_surv:
    proposals.append({
        "role": "conservative-repair",
        "title": f"Kill {len(py_surv)} surviving py_pit mutant(s) in verify.py",
        "ice": round(9 * 9 / 2, 1),
        "evidence": [f"L{s['line']} {s['kind']} {s['description']}" for s in py_surv[:6]],
        "tier": "Tier-3",
        "stop_rule": "Drop if verify.py py_pit score does not rise or any existing test regresses.",
    })
  alien_pit_sum = audit.get("alien_pit", {}).get("summary") or {}
  if alien_pit_sum.get("survived", 0) > 0:
    proposals.append({
        "role": "conservative-repair",
        "title": f"Kill {alien_pit_sum['survived']} surviving alien-pit mutant(s) in alien/pele_eng_kernel.aln",
        "ice": round(9 * 9 / 2, 1),
        "evidence": [f"score_bps={alien_pit_sum.get('score_bps')}"],
        "tier": "Tier-2",
        "stop_rule": "Drop if alien-pit score drops below 9000 bps or unviable > 0.",
    })
  proposals.append({
      "role": "independent-exploration",
      "title": "Paired public A/B smoke on beam-mini, footing-mini, diaphragm-mini (with vs without pele_calc_mcp)",
      "ice": round(8 * 8 / 2, 1),
      "evidence": ["Issues #9 & #11: measure tool-use gain on free-tier Gemini before gated dev rerun"],
      "tier": "Tier-2",
      "stop_rule": "Drop MCP pack expansion if pack arm fails to beat baseline after 2 paired runs/task.",
  })
  proposals.append({
      "role": "adversarial-audit",
      "title": "Audit verify.py OOXML & IFC/DXF edge cases + verifier-taint compliance before 2027-01-05 deadline",
      "ice": round(8 * 9 / 3, 1),
      "evidence": [
          f"codegraph={audit.get('codegraph_summary', 'n/a')}",
          "Zero secrets, taskbridge.py byte-identical, no competition data in repo",
      ],
      "tier": "Tier-3",
      "stop_rule": "5-round empirical short-circuit: close every speculative finding with a concrete unittest.",
  })
  proposals.sort(key=lambda p: p["ice"], reverse=True)
  return proposals


def _format_report_md(report: dict) -> str:
  pub = report.get("synthetic_benchmark", {})
  pyp = report.get("py_pit_verify", {})
  apit = report.get("alien_pit", {})
  ah = report.get("alien_harness", {})
  lines = [
      "# AI Kit PELE Harness — Local Autonomous Self-Improve Report",
      f"_Generated {report['generated_at']} · mode=`{report['mode']}` · spend=`$0.00`_",
      "",
      "## Deterministic Gates",
      f"- Pre-push gate (`tools/pre_push_gate.py --full`): **{report['pre_push_gate']['status']}**",
      f"- `alien-harness` RPC (`/graph`, `/skills`, `/hooks`, `/principles`): **{'OK' if ah.get('available') and ah.get('returncode') == 0 else 'WARN'}**",
      f"- `alien-pit` (`alien/pele_eng_kernel.aln`): **{apit.get('status', 'SKIP')}** (`{json.dumps(apit.get('summary', {}))[:180]}`)",
      f"- `py_pit` (`verify.py`): **{pyp.get('verdict', 'n/a')}** — **{pyp.get('score_bps', 0)} bps ({pyp.get('score_pct', 0.0)}%)**, "
      f"killed={pyp.get('killed', 0)}, survived={pyp.get('survived', 0)}, flaky={pyp.get('flaky', 0)}",
      f"- Synthetic public benchmark (3 tasks, zero competition data): mean=**{pub.get('mean_score', 0.0):.4f}** "
      f"(all_perfect={pub.get('all_perfect')})",
      f"- Live LLM target: provider=`{report.get('dry_run_plan', {}).get('provider', 'deepseek')}`, "
      f"model=`{report.get('dry_run_plan', {}).get('model', 'deepseek-chat')}`, "
      f"key_configured=`{report.get('dry_run_plan', {}).get('api_key_configured', bool(os.environ.get('DEEPSEEK_API_KEY')))}`",
      "",
      "## TTHE 3-Role Ranked Proposals (`I*C/E`)",
  ]
  for i, prop in enumerate(report.get("proposals") or [], 1):
    lines.append(f"{i}. **[{prop['role']}]** ({prop['tier']}, I*C/E={prop['ice']}): {prop['title']}")
    lines.append(f"   - Stop rule: {prop['stop_rule']}")
  lines += [
      "",
      "## Local Harness Ecosystem",
  ]
  for name, info in sorted((report.get("ecosystem") or {}).items()):
    st = f"present @ `{info['head']}`" if info.get("present") else "not cloned"
    lines.append(f"- `{name}`: {st}")
  return "\n".join(lines) + "\n"


def resolve_llm_env_key(provider: str) -> str:
  """Selects the active API key env var, prioritizing DeepSeek when provider is deepseek."""
  p = provider.strip().lower()
  if p == "deepseek":
    return "DEEPSEEK_API_KEY" if os.environ.get("DEEPSEEK_API_KEY") else ""
  if p in ("google", "gemini"):
    return "GEMINI_API_KEY" if os.environ.get("GEMINI_API_KEY") else ""
  if p == "anthropic":
    return "ANTHROPIC_API_KEY" if os.environ.get("ANTHROPIC_API_KEY") else ""
  for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
    if os.environ.get(k):
      return k
  return ""


def build_alien_harness_live_cmd(
    ah: str,
    wt_dir: Path,
    db: str,
    provider: str,
    model: str,
    api_dialect: str,
    api_base: str,
    key_env: str,
    mcp_args: list[str] | None = None,
) -> list[str]:
  """Builds the alien-harness live RPC command. `mcp_args` replaces the default pele-calc and pit-flaky servers."""
  py = _python_bin()
  cmd = [
      ah, "--mode", "rpc", "--live-llm",
      "--provider", provider,
      "--model", model,
      "--api-key-env", key_env,
      "--workspace", str(wt_dir),
      "--db", db,
      "--allow-write", "--allow-bash",
      "--max-turns", "64",
      "--sandbox", "auto",
      "--trust-repo-hooks",
  ]
  if mcp_args is None:
    mcp_args = ["--mcp-stdio", f"pele-calc={py} {wt_dir / 'tools' / 'pele_calc_mcp.py'}"]
    if DEFAULT_PIT_FLAKY_MCP.is_file():
      mcp_args += ["--mcp-stdio", f"pit-flaky={py} {DEFAULT_PIT_FLAKY_MCP}"]
  cmd += mcp_args
  if api_dialect:
    cmd += ["--api-dialect", api_dialect]
  if api_base:
    cmd += ["--api-base", api_base]
  return cmd


def build_alien_harness_reviewer_cmd(
    ah: str,
    wt_dir: Path,
    db: str,
    provider: str,
    model: str,
    api_dialect: str,
    api_base: str,
    key_env: str,
) -> list[str]:
  """Builds a fresh, read-only independent reviewer alien-harness RPC command (no write/bash)."""
  cmd = [
      ah, "--mode", "rpc", "--live-llm",
      "--provider", provider,
      "--model", model,
      "--api-key-env", key_env,
      "--workspace", str(wt_dir),
      "--db", db,
      "--max-turns", "64",
      "--sandbox", "auto",
  ]
  if api_dialect:
    cmd += ["--api-dialect", api_dialect]
  if api_base:
    cmd += ["--api-base", api_base]
  return cmd


def _raise_output_limit(body: bytes, max_output_tokens: int) -> bytes:
  try:
    data = json.loads(body)
  except ValueError:
    return body
  limit = data.get("max_tokens") if isinstance(data, dict) else None
  if not isinstance(limit, int) or not 0 < limit < max_output_tokens:
    return body
  return json.dumps({**data, "max_tokens": max_output_tokens}).encode("utf-8")


def _shorten_stream_line(line: bytes) -> bytes:
  """Drops what every streamed event repeats (ids, names, nulls).

  alien-harness stops reading an answer after 16 MiB. At about 314 bytes per token that is 53,000 tokens.
  """
  if not line.startswith(b"data: {"):
    return line
  try:
    event = json.loads(line[6:])
  except ValueError:
    return line
  if not event.get("choices") and not event.get("usage"):
    return line  # for example an error
  for field in ("id", "object", "created", "system_fingerprint"):
    event.pop(field, None)
  for choice in event.get("choices") or []:
    for part in (choice, choice.get("delta") or {}):
      for field in [k for k, v in part.items() if v is None]:
        del part[field]
  if event.get("usage") is None:
    event.pop("usage", None)
  return b"data: " + json.dumps(event, separators=(",", ":")).encode("utf-8") + b"\n"


@contextlib.contextmanager
def _macos_tls_bridge_if_needed(provider: str, api_base: str, max_output_tokens: int = 0):
  """Loopback HTTPS bridge on macOS when alien's Linux-only CA paths are absent.

  alien-harness always asks for at most 4096 output tokens and has no option for it. An agent that
  thinks longer is cut off before it edits anything. `max_output_tokens` raises the limit on the way
  through the bridge; without the bridge it has no effect.
  """
  if (
      sys.platform != "darwin"
      or api_base
      or provider.strip().lower() != "deepseek"
      or os.path.isfile("/etc/ssl/certs/ca-certificates.crt")
      or os.path.isfile("/etc/pki/tls/certs/ca-bundle.crt")
  ):
    yield api_base
    return

  ssl_ctx = ssl.create_default_context()

  class BridgeHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
      length = int(self.headers.get("Content-Length", "0"))
      body = _raise_output_limit(self.rfile.read(length) if length > 0 else b"", max_output_tokens)
      fwd_headers = {
          k: v for k, v in self.headers.items()
          if k.lower() in ("authorization", "content-type", "accept", "x-api-key", "anthropic-version")
      }
      fwd_headers["Host"] = "api.deepseek.com"
      conn = http.client.HTTPSConnection("api.deepseek.com", 443, context=ssl_ctx, timeout=180)
      try:
        conn.request("POST", urlsplit(self.path).path, body=body, headers=fwd_headers)
        resp = conn.getresponse()
        self.send_response(resp.status)
        for hk, hv in resp.getheaders():
          if hk.lower() not in ("transfer-encoding", "connection", "content-encoding", "content-length"):
            self.send_header(hk, hv)
        self.end_headers()
        shorten = max_output_tokens and "text/event-stream" in (resp.getheader("Content-Type") or "")
        while True:
          chunk = _shorten_stream_line(resp.readline()) if shorten else resp.read(4096)
          if not chunk:
            break
          self.wfile.write(chunk)
          self.wfile.flush()
      finally:
        conn.close()

    def log_message(self, *a):
      pass

  srv = ThreadingHTTPServer(("127.0.0.1", 0), BridgeHandler)
  t = threading.Thread(target=srv.serve_forever, daemon=True)
  t.start()
  try:
    yield f"http://127.0.0.1:{srv.server_port}"
  finally:
    srv.shutdown()
    srv.server_close()


def run_live_worktree_round(
    rounds: int,
    model: str,
    provider: str,
    api_dialect: str = "openai",
    api_base: str = "",
) -> dict:
  """Opt-in live evolution round using alien-harness (DeepSeek API default) in an isolated git worktree."""
  key_env = resolve_llm_env_key(provider)
  if not key_env:
    want = "DEEPSEEK_API_KEY" if provider == "deepseek" else "DEEPSEEK_API_KEY/GEMINI_API_KEY/OPENAI_API_KEY"
    return {"status": "BLOCKED", "provider": provider, "reason": f"missing API key env ({want})"}
  capped = min(max(1, rounds), MAX_EMPIRICAL_ROUNDS)
  ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
  branch = f"improve/auto-{ts}"
  wt_dir = ROOT / ".alien-worktrees" / f"improve-{ts}"
  wt_dir.parent.mkdir(parents=True, exist_ok=True)
  add = subprocess.run(
      ["git", "-C", str(ROOT), "worktree", "add", "-b", branch, str(wt_dir), "HEAD"],
      capture_output=True, text=True,
  )
  if add.returncode != 0:
    return {"status": "ERROR", "reason": add.stderr.strip()[:300]}
  base = subprocess.run(
      ["git", "-C", str(ROOT), "rev-parse", branch], capture_output=True, text=True, check=True,
  ).stdout.strip()
  changed = []
  try:
    ah = _alien_harness_bin()
    prompt = (
        "Load /skill:alien-harness-auto-improve and /skill:pit-mutation-testing. "
        "Run /graph audit and inspect runs/improve/latest.md (or verify.py survivors). "
        "Propose and implement ONE focused conservative-repair improvement with tests, "
        "run unittest + ruff, and never modify taskbridge.py or competition results."
    )
    with tempfile.TemporaryDirectory(prefix="pele-live-db-") as db, _macos_tls_bridge_if_needed(provider, api_base) as eff_base:
      cmd = build_alien_harness_live_cmd(
          ah, wt_dir, db, provider, model, api_dialect, eff_base, key_env,
      )
      proc = proc_tree.run(
          cmd,
          input=json.dumps({"type": "prompt", "message": prompt}) + "\n",
          timeout=600,
      )
    try:
      changed, diff_patch, _tree = collect_changes(ROOT, wt_dir, base)
    except RuntimeError as exc:
      return {"status": "ERROR", "branch": branch, "reason": f"no snapshot: {exc}"}
    taints = check_verifier_taint(changed, diff_patch)
    if taints:
      return {"status": "REJECTED_TAINT", "branch": branch, "taints": taints}
    return {
        "status": "COMPLETED" if proc.returncode == 0 else "ERROR",
        "provider": provider,
        "model": model,
        "api_dialect": api_dialect,
        "rounds_cap": capped,
        "branch": branch,
        "worktree": str(wt_dir),
        "changed_files": changed,
        "returncode": proc.returncode,
    }
  finally:
    # Keep worktree only if there are clean untainted changes; clean up empty/failed worktrees.
    if not changed:
      subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt_dir)], capture_output=True)
      subprocess.run(["git", "-C", str(ROOT), "branch", "-D", branch], capture_output=True)


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--mode", choices=("audit", "evolve-dry", "evolve-live"), default="audit")
  ap.add_argument("--skip-alien-pit", action="store_true")
  ap.add_argument("--skip-py-pit", action="store_true")
  ap.add_argument("--py-pit-max", type=int, default=0, help="cap py_pit mutants (0=all)")
  ap.add_argument("--py-pit-k", type=int, default=1, help="K repeated runs per mutant")
  ap.add_argument("--max-rounds", type=int, default=2)
  ap.add_argument("--provider", default=os.environ.get("PELE_LLM_PROVIDER", "deepseek"))
  ap.add_argument("--model", default=os.environ.get("PELE_LLM_MODEL", "deepseek-chat"))
  ap.add_argument("--api-dialect", default=os.environ.get("PELE_LLM_DIALECT", "openai"),
                  help="wire dialect for alien-harness (openai or anthropic for DeepSeek)")
  ap.add_argument("--api-base", default=os.environ.get("PELE_LLM_API_BASE", ""),
                  help="optional API base override (default: https://api.deepseek.com/v1)")
  ap.add_argument("--out-dir", default=str(ROOT / "runs" / "improve"))
  args = ap.parse_args(argv)

  killed, reason = kill_switch_active()
  if killed:
    print(f"[auto-improve] STOPPED by kill switch ({reason})")
    return 0

  started = time.monotonic()
  ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
  out_dir = Path(args.out_dir)
  out_dir.mkdir(parents=True, exist_ok=True)

  gate_rc = pre_push_gate.main(["--full", "--base", "main"])
  ah_res = _run_alien_harness_rpc(
      ["/graph audit", "/skills", "/hooks", "/principles verify PASS verify.py | PASS verify.py"],
      trust_repo_hooks=True,
  )
  cg_text = (ah_res.get("replies") or {}).get("/graph audit", "")
  cg_line = cg_text.splitlines()[0] if cg_text else "unavailable"

  synth = run_synthetic_public_benchmark()
  apit = {"status": "SKIP"} if args.skip_alien_pit else run_alien_pit_gate(9000)
  pyp = (
      {"verdict": "skip", "score_bps": 0, "score_pct": 0.0}
      if args.skip_py_pit
      else run_py_pit_gate("verify.py", k_runs=args.py_pit_k, max_mutants=args.py_pit_max)
  )
  eco = probe_ecosystem_harnesses()

  report = {
      "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
      "mode": args.mode,
      "elapsed_s": round(time.monotonic() - started, 2),
      "pre_push_gate": {"status": "PASS" if gate_rc == 0 else "FAIL", "returncode": gate_rc},
      "codegraph_summary": cg_line,
      "alien_harness": ah_res,
      "alien_pit": apit,
      "py_pit_verify": {k: v for k, v in pyp.items() if k != "mutants"},
      "synthetic_benchmark": synth,
      "ecosystem": eco,
  }
  report["proposals"] = build_tthe_proposals(report)

  if args.mode == "evolve-live":
    report["live_evolution"] = run_live_worktree_round(
        args.max_rounds, args.model, args.provider, args.api_dialect, args.api_base,
    )
  elif args.mode == "evolve-dry":
    report["dry_run_plan"] = {
        "provider": args.provider,
        "model": args.model,
        "api_dialect": args.api_dialect,
        "endpoint": args.api_base or (
            "https://api.deepseek.com/anthropic/v1/messages"
            if args.provider == "deepseek" and args.api_dialect == "anthropic"
            else "https://api.deepseek.com/v1/chat/completions"
            if args.provider == "deepseek"
            else "provider-default"
        ),
        "api_key_configured": bool(resolve_llm_env_key(args.provider)),
        "worktree_pattern": ".alien-worktrees/improve-<UTC>",
        "max_rounds": min(args.max_rounds, MAX_EMPIRICAL_ROUNDS),
        "roles": ["conservative-repair", "independent-exploration", "adversarial-audit"],
        "spend_usd": 0.0,
        "auto_merge": False,
    }

  json_path = out_dir / f"improve-{ts}.json"
  md_path = out_dir / f"improve-{ts}.md"
  latest_md = out_dir / "latest.md"
  json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
  md_body = _format_report_md(report)
  md_path.write_text(md_body, encoding="utf-8")
  latest_md.write_text(md_body, encoding="utf-8")

  print(md_body)
  print(f"[auto-improve] report -> {md_path} ({json_path})")
  if gate_rc != 0 or apit.get("status") == "FAIL" or not synth.get("all_perfect"):
    return 1
  return 0


if __name__ == "__main__":
  proc_tree.exit_on_signals()
  sys.exit(main())
