---
name: alien-harness-auto-improve
description: Autonomous local self-improvement workflow uniting alien-harness (RPC, CoW branches, worktrees, fail-closed hooks, /graph), alienlang/alien tiered review & pre-push gates, TTHE 3-role evolution, vACT spec adequacy, oss-maintainer-agent kill-switch/dry-run/rate-cap, herdr-jev verifier-taint prevention, and PIT mutation ratchets.
---

# Alien-Harness Autonomous Self-Improvement Workflow Skill

Use this skill to run, audit, extend, or troubleshoot the local automated harness improvement loop (`tools/auto_improve.py` + `scripts/run-auto-improve.sh`).

## Architectural Synthesis (5 Sources Unified)

1. **`alien-harness` (v0.8.0+wave2+codegraph at `~/.local/bin/alien-harness`)**:
   - Sub-50ms `/graph audit` (hubs, dependency cycles, smells), `/map`, `/principles verify`, `/verify`, `/skills`, fail-closed `.agents/hooks.json` (exit code 2 = unconditional deny), isolated `.alien-worktrees/` execution, and CoW AlienDB session memory.
2. **`alienlang/alien` Workflow Discipline**:
   - Mechanical pre-commit / pre-push gates (`tools/pre_push_gate.py`, `.githooks/`), tiered `3/2/1` path classification (`serve.py`/`verify.py`/`.github/` = Tier 3), Big-O complexity audit, zero secrets/blobs/competition-data leaks, and the **5-round empirical short-circuit rule** (stop debating, measure empirically).
3. **`tuannx/TTHE` (Test-Time Harness Evolution)**:
   - 3-role proposer topology over isolated branches/worktrees:
     - `conservative-repair`: kill PIT survivors, fix ruff/unittest/codegraph issues, tighten edge guards.
     - `independent-exploration`: add verified engineering MCP tools, verifier integrity rules, prompt/loop improvements.
     - `adversarial-audit`: read-only review checking Big-O, SKY truthfulness, security, and verifier-taint.
4. **`tuannx/vACT` + `AIKitLLC/alien-pit` + `tuannx/pit-flaky-mcp`**:
   - Behavioral adequacy ratchet: reject weak specs/tests via `alien-pit >= 9000 bps` (0 unviable on `.aln` kernel), `tools/py_pit.py` AST mutation gate with K-run flaky stability classification (`KILLED_CONFIRMED / SURVIVED_CONFIRMED / FLAKY_SUSPECT / BASELINE_FLAKY`), and zero LLM judges in verdicts.
5. **`AIKitLLC/oss-maintainer-agent` + `tony-aikit/herdr-jev` Guardrails**:
   - **Dry-run by default** (`--mode audit` / `--mode evolve-dry` spend `$0`).
   - **Kill switch**: `touch ~/.pele-improve-kill` or `PELE_IMPROVE_KILL=1` aborts immediately before any side effect.
   - **Verifier-taint guard** (from `herdr-jev`): reject any candidate patch that weakens `verify.py` thresholds, deletes/skips tests, modifies `taskbridge.py`, or edits `.arcade-attest/decision-record.json` to hide failures.
   - **CI before merge / zero Kaggle submit**: autonomous runs commit ONLY to isolated branches (`improve/<utc>`), reach the fork's `main` only through a PR with green CI (`--pr-merge-repo`), and log structured JSON + Markdown evidence under `runs/improve/`.

## Standard Local Commands

```bash
# 1. Deterministic $0 full health + PIT + codegraph + synthetic benchmark audit
bash scripts/run-auto-improve.sh --mode audit

# 2. Dry-run 3-role TTHE proposal cycle inside an isolated git worktree ($0)
bash scripts/run-auto-improve.sh --mode evolve-dry

# 3. Live DeepSeek API evolution cycle (opt-in; attaches pele-calc + pit-flaky MCP servers in isolated worktree)
DEEPSEEK_API_KEY=... bash scripts/run-auto-improve.sh --mode evolve-live --max-rounds 2
# Supports --model deepseek-chat (default) or deepseek-reasoner, and --api-dialect openai|anthropic

# 4. Run PELE harness directly on synthetic tasks using DeepSeek API + pele_calc_mcp
DEEPSEEK_API_KEY=... .venv/bin/python run_local.py --provider deepseek --model deepseek-chat \
  --task tasks/beam-mini --mcp-server "pele-calc=.venv/bin/python tools/pele_calc_mcp.py"

# 5. Install macOS launchd 6-hour local audit/improve schedule (evolve-dry by default; pass evolve-live when key is in ~/.config/aikit-pele/deepseek.env or Keychain)
bash deploy/local/install-local-workflow.sh evolve-dry
```

## Stop & Escalation Rules

- Stop immediately on kill switch, `BASELINE_FLAKY`, verifier taint, secret scan hit, or `alien-pit < 9000 bps`.
- Never alter verified competition tables in `README.md` or `maintainer/goal.json` from synthetic/public task runs (`AGENTS.md` #1/#4).
- Escalate to owner for: merging branches to `main`, adding repo secrets, spending `> $0`, or Kaggle submission.
