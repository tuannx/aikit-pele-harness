# Local Autonomous Self-Improvement Workflow (`alien-harness` × `alienlang/alien` × PELE)

This document describes the local macOS autonomous self-improvement architecture built for
`aikit-pele-harness`, uniting:

- **`alien-harness` (`v0.8.0+wave2+codegraph`)**: native `< 3 ms` cold-start agent runtime,
  `/graph audit`, progressive-disclosure `/skills`, fail-closed `.agents/hooks.json`,
  isolated `.alien-worktrees/`, CoW AlienDB memory, and `/principles verify`.
- **`alienlang/alien` engineering workflow**: mechanical `.githooks/` pre-commit & pre-push gates
  (`tools/pre_push_gate.py`), tiered `3 / 2 / 1` path review rules, directory density cap (`<= 50`),
  Big-O / AST hygiene, secret & competition-data exclusion, and the 5-round empirical short-circuit.
- **`AIKitLLC/alien-pit` + `tools/py_pit.py` + `tuannx/pit-flaky-mcp`**: deterministic PIT mutation
  testing (`>= 9000 bps`, `0` unviable on `alien/pele_eng_kernel.aln`; Python AST mutation + K-run
  stability classification on `verify.py` and Python modules) with zero LLM judge in verdicts.
- **`tuannx/TTHE` + `tuannx/vACT`**: 3-role fixed-branch proposer topology (`conservative-repair`,
  `independent-exploration`, `adversarial-audit`) ranked by `I*C/E` and gated by mutation adequacy.
- **`AIKitLLC/oss-maintainer-agent` + `tony-aikit/herdr-jev`**: `$0` dry-run default, instant kill
  switch (`~/.pele-improve-kill` or `PELE_IMPROVE_KILL=1`), verifier-taint blocking, rate caps,
  merge to the fork's `main` only through a PR with green CI, zero repo secrets, and zero Kaggle submission without owner GO.

## Feedback for the Improvement Agent (`tools/pit_mcp.py`)

`tools/pele_improve_loop.py` attaches one MCP server to the agent. Its tool `surviving_mutants` runs
the agent's tests and lists the mutants they still miss. In a trial with 3 modules and 2 runs of each
setup (`deepseek-flash`, 16,000 output tokens), the average gain per round was 3829 bps with it, 923
bps without any MCP server, and 962 bps with `pele-calc` and `pit-flaky`, which were hardly ever used.
A round took about 3 times as long and cost about twice as much. The tool also tells the agent when its
time is up, because an agent that is stopped in the middle leaves unfinished edits behind.

The tool runs the agent's tests before its changes are recorded. On macOS it therefore runs in a sandbox: it can
write only to one temporary folder of the round, has no network except localhost, cannot signal other processes, and
cannot read the folders with the API key, `gh` or SSH logins. That stops accidents and simple tricks, not code that looks
for a way out: it can, for example, still read the environment of running processes.

Since that trial the output limit in the loop is 64,000 tokens per answer (DeepSeek allows 393,216). alien-harness
reads at most 16 MiB of a streamed answer, about 53,000 tokens, so the macOS bridge in `tools/auto_improve.py` also
drops the ids and empty fields that DeepSeek repeats for every token.

## Red and Blue Team (`tools/red_blue.py`)

Two extra sessions look at a round twice: before the agent starts (plan) and after the score and the gate passed,
right before the commit, the PR and the merge (release). The blue team works out how the change succeeds and defends
it; the red team works out how it fails and attacks it.

| `--red-blue` | When they are asked |
|---|---|
| `stuck` (default) | when the last 3 rounds on the target were discarded or refused by CI, also across runs |
| `always` | in every round |
| `off` | never |

They are isolated: each is a new read-only session that gets only facts (survivors, reasons of the failed rounds, the
diff), never what the main agent or the other team thought. Only up to 5 short points per team go back, to the agent
before the plan and to the independent reviewer before the commit. They cannot approve or reject anything, and an
unusable answer changes nothing. Their cost counts towards `--max-spend-usd`, which is checked
between rounds: one round can go over it. With `--no-review` nobody would weigh
their points at the release, so they are asked only before the plan.

## Installed Specialized Skills

Available both globally (`~/.gemini/config/skills/`) and natively inside `alien-harness`
(`.alien-harness/skills/` via `.alien-harness.sexp`):

1. `engineering-computation-verifier` — SI/US dimensional analysis, dual-method cross-checking,
   `pele_calc_mcp` & `alien-sci` usage, OOXML/JSON numeric integrity.
2. `pit-mutation-testing` — `alien-pit >= 9000 bps`, `tools/py_pit.py`, `pit-flaky-mcp` K-run
   stability classification (`KILLED_CONFIRMED / SURVIVED_CONFIRMED / FLAKY_SUSPECT / BASELINE_FLAKY`).
   Tests that read the source of their target get no score (`TESTS_READ_SOURCE_TEXT`).
3. `structural-geotech-engineering` — Beams, buckling, ASCE 7 seismic/wind diaphragms, chords,
   Terzaghi/Vesic/Meyerhof bearing capacity, elastic & 1D NC/OC settlement, Rankine shoring.
4. `mep-fire-site-engineering` — Data hall cooling loads, pipe Darcy-Weisbach hydraulics,
   ASTM E119 fire-test validation memos, site/landscape/CAD/IFC/OOXML QA.
5. `alien-harness-auto-improve` — Full local self-improvement orchestration runbook.

## Quick Commands

```bash
# Install local mechanical pre-commit and pre-push git hooks
make install-hooks

# Full deterministic check (Pure-Alien --caps none + GC64K + ruff + unittest + notebook + /graph)
make check

# Pure-Alien PIT mutation gate (>= 9000 bps, 0 unviable)
make pit

# Python AST mutation gate with K-run stability classification
make py-pit

# Run deterministic $0 audit + 3-task synthetic public benchmark + TTHE proposal ranking
bash scripts/run-auto-improve.sh --mode audit

# Dry-run evolution plan ($0)
bash scripts/run-auto-improve.sh --mode evolve-dry

# Opt-in live LLM evolution via DeepSeek API inside an isolated git worktree
# Default: --provider deepseek --model deepseek-chat --api-dialect openai (https://api.deepseek.com/v1)
# Also supports --model deepseek-reasoner and --api-dialect anthropic (https://api.deepseek.com/anthropic/v1/messages)
DEEPSEEK_API_KEY=... bash scripts/run-auto-improve.sh --mode evolve-live --max-rounds 2

# Run PELE harness directly on public tasks with DeepSeek API + pele_calc_mcp
DEEPSEEK_API_KEY=... .venv/bin/python run_local.py --provider deepseek --model deepseek-chat \
  --task tasks/beam-mini \
  --mcp-server "pele-calc=.venv/bin/python tools/pele_calc_mcp.py"

# Store DEEPSEEK_API_KEY locally outside git (loaded automatically by scripts/run-auto-improve.sh)
mkdir -p ~/.config/aikit-pele && chmod 700 ~/.config/aikit-pele
printf 'DEEPSEEK_API_KEY=your_key_here\n' > ~/.config/aikit-pele/deepseek.env && chmod 600 ~/.config/aikit-pele/deepseek.env
# Or save in macOS Keychain:
# security add-generic-password -U -a "$USER" -s DEEPSEEK_API_KEY -w

# Install macOS 6-hour launchd schedule (runs evolve-dry at 00:17, 06:17, 12:17, 18:17; pass evolve-live to enable live DeepSeek rounds)
bash deploy/local/install-local-workflow.sh evolve-dry
```

## Safety & Truthfulness Policy (`AGENTS.md`)

- Synthetic public tasks (`tasks/beam-mini`, `tasks/footing-mini`, `tasks/diaphragm-mini`) are for
  local/Colab smoke & regression verification only and are **never** averaged into the verified
  8-task competition table in `README.md`.
- Kill switch: `touch ~/.pele-improve-kill` (or `PELE_IMPROVE_KILL=1`) halts scheduled runs cleanly.
- Verifier taint: candidate diffs that modify `taskbridge.py`, weaken `.arcade-attest/decision-record.json`,
  add `@unittest.skip`, or lower `PIT_MIN_SCORE` below `9000` are automatically rejected.
