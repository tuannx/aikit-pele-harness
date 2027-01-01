---
name: pit-mutation-testing
description: Deterministic PIT mutation testing and K-run flaky-test stability classification across Pure-Alien (alien-pit >= 9000 bps, 0 unviable), Python AST (tools/py_pit.py), and JVM/pytest (pit-flaky-mcp), with zero LLM judge.
---

# PIT Mutation Testing & Flaky-Test Verification Skill

Use this skill whenever hardening core logic, raising test rigor, preventing tautological/weak specs (vACT principle), or gating autonomous harness improvements.

## Core Doctrine (Zero LLM Judge)

- A test suite that passes on production code proves only absence of obvious crashes; **mutation testing** proves tests actually fail when logic breaks.
- Never grade test adequacy with an LLM judge. Use deterministic mutation kills and K-run stability verdicts:
  - `KILLED_CONFIRMED`: mutant fails deterministically across all K runs.
  - `SURVIVED_CONFIRMED`: mutant passes deterministically across all K runs (test gap or equivalent mutant).
  - `FLAKY_SUSPECT`: status changes across K runs (flag `warn`, isolate non-determinism before trusting score).
  - `BASELINE_FLAKY`: unmutated control test failed (hard `block` — untrustworthy verdict).
  - `TESTS_READ_SOURCE_TEXT`: a test reads the source file of its target, so it can spot mutants by their text (hard `block`, no score).

## Lane 1: Pure-Alien Leaf Libraries (`alien-pit >= 9000 bps`)

1. Isolate pure logic in a `--strict-types --caps none` leaf module (e.g. `alien/pele_eng_kernel.aln`).
2. Verify format and strict pure typecheck first:
   ```bash
   ALIEN_DIR="$HOME/.gemini/antigravity/scratch/alienlang/alien"
   "$ALIEN_DIR/build/alien-fmt" --check alien/pele_eng_kernel.aln alien/pit_pele_eng_test.aln
   "$ALIEN_DIR/build/alien" --check-only --strict-types --caps none \
     --lib-dir alien --lib-dir "$ALIEN_DIR/lib" --file alien/pele_eng_kernel.aln
   ```
3. Run `alien-pit` with parallel staging and strict threshold (`>= 9000 bps`, `0` unviable):
   ```bash
   ~/.local/bin/alien-pit run --target alien/pele_eng_kernel.aln --jobs 8 --stage-dir . \
     --stage-exclude ".git,.venv,runs,artifacts,build,.alien-worktrees,results/records" \
     --min-score 9000 \
     --build-cmd "mkdir -p build && $ALIEN_DIR/build/alien --no-cache --strict-types --lib-dir alien --lib-dir $ALIEN_DIR/lib --file alien/pit_pele_eng_test.aln --link-exe build/pit-pele-eng-test" \
     --test-cmd "./build/pit-pele-eng-test" \
     --json build/pit_pele_eng_report.json --md build/pit_pele_eng_report.md
   ```
4. Always run the compiled test binary under BOTH default GC and constrained `--gc-size 65536`!

## Lane 2: Python Harness Modules (`tools/py_pit.py`)

Run zero-dependency AST mutation testing with K-run flaky classification on Python modules (`verify.py`, `tools/pele_calc_mcp.py`, etc.):
```bash
"$PWD/.venv/bin/python" tools/py_pit.py \
  --repo . --target verify.py \
  --test-cmd "\"$PWD/.venv/bin/python\" -m unittest tests/test_verify_paths.py tests/test_verify_formats.py" \
  --jobs 4 --k-runs 1 --min-score-bps 8000 \
  --json-out runs/py_pit_verify.json --md-out runs/py_pit_verify.md
```
Use `--k-runs 2` or `3` when investigating `FLAKY_SUSPECT` mutants.

## Lane 3: `pit-flaky-mcp` Stdio MCP Server

For Maven/Gradle/pytest repos or K-run JUnit/PIT XML classification, attach local `/Users/tonynguyen/.gemini/antigravity/scratch/pit-flaky-mcp/src/server.py` over stdio MCP (`alien-harness --mcp-stdio "pit-flaky=python3 $HOME/.gemini/antigravity/scratch/pit-flaky-mcp/src/server.py"`).

## Mutant-Killing Checklist (How to Kill Survivors Cleanly)

- **Boundary (`<` <-> `<=`, `>` <-> `>=`)**: test exact threshold equality (`x == limit`, `x == 0.0`, `x == 60.0`) AND one epsilon above/below.
- **Condition negation (`and` <-> `or`, drop `not`)**: test invalid inputs ONE parameter at a time while keeping every other parameter valid!
- **Arithmetic (`+` <-> `-`, `*` <-> `/`)**: use non-trivial asymmetric values (avoid `0`, `1`, `2` where `2+2 == 2*2` or `x*1 == x/1`).
- **Floating-point NaN/Inf**: always test `NaN`, `+Inf`, `-Inf` on guard predicates (IEEE-754 flips `(not (< NaN x))` to true when guards are mutated!).
- **Never weaken assertions or alter verifier config** to game a score (verifier taint is a hard blocker).
