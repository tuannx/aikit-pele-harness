# Makefile for AI Kit PELE Harness + Alien-Harness Autonomous Self-Improve Workflow
# Pin upstream Alien checkout via ALIEN_DIR when compiling Pure-Alien engineering kernels.

ALIEN_DIR ?= $(HOME)/.gemini/antigravity/scratch/alienlang/alien
ALIEN_BIN := $(ALIEN_DIR)/build/alien
ALIEN_FMT := $(ALIEN_DIR)/build/alien-fmt
ALIEN_PIT ?= $(shell command -v alien-pit 2>/dev/null || echo $(HOME)/.local/bin/alien-pit)
ALIEN_HARNESS ?= $(shell command -v alien-harness 2>/dev/null || echo $(HOME)/.local/bin/alien-harness)
PYTHON ?= $(shell [ -x "$(CURDIR)/.venv/bin/python" ] && echo "$(CURDIR)/.venv/bin/python" || echo python3)
RUFF ?= $(shell [ -x "$(CURDIR)/.venv/bin/ruff" ] && echo "$(CURDIR)/.venv/bin/ruff" || command -v ruff)
PIT_JOBS ?= 8
PIT_MIN_SCORE ?= 9000
PY_PIT_MIN_SCORE ?= 8000

.PHONY: install-hooks check check-alien test pit py-pit codegraph improve-audit improve-dry clean

install-hooks:
	chmod +x .githooks/pre-commit .githooks/pre-push scripts/*.sh deploy/local/install-local-workflow.sh
	git config core.hooksPath .githooks
	$(PYTHON) tools/pre_push_gate.py --self-test
	@echo "[ok] installed git hooks at core.hooksPath=.githooks"

check-alien:
	@if [ -x "$(ALIEN_FMT)" ] && [ -x "$(ALIEN_BIN)" ]; then \
	  "$(ALIEN_FMT)" --check alien/pele_eng_kernel.aln alien/pit_pele_eng_test.aln; \
	  "$(ALIEN_BIN)" --check-only --strict-types --caps none --lib-dir alien --lib-dir "$(ALIEN_DIR)/lib" --file alien/pele_eng_kernel.aln; \
	  mkdir -p build; \
	  "$(ALIEN_BIN)" --strict-types -O2 --lib-dir alien --lib-dir "$(ALIEN_DIR)/lib" --file alien/pit_pele_eng_test.aln --link-exe build/pit-pele-eng-test; \
	  ./build/pit-pele-eng-test; \
	  ./build/pit-pele-eng-test --gc-size 65536; \
	else \
	  echo "[SKIP] check-alien: alien toolchain not found at $(ALIEN_DIR)"; \
	fi

check: check-alien
	$(PYTHON) tools/pre_push_gate.py --self-test
	$(PYTHON) tools/pre_push_gate.py --full --base main

test:
	$(PYTHON) -m unittest discover -s tests -v

pit:
	@if [ ! -x "$(ALIEN_PIT)" ] || [ ! -x "$(ALIEN_BIN)" ]; then \
	  echo "[SKIP] pit: alien-pit or alien compiler not found"; exit 0; \
	fi
	mkdir -p build
	"$(ALIEN_PIT)" run --target alien/pele_eng_kernel.aln --jobs "$(PIT_JOBS)" --stage-dir . \
	  --stage-exclude ".git,.venv,runs,artifacts,build,.alien-worktrees,results/records" \
	  --min-score "$(PIT_MIN_SCORE)" \
	  --build-cmd "mkdir -p build && $(ALIEN_BIN) --no-cache --strict-types --lib-dir alien --lib-dir $(ALIEN_DIR)/lib --file alien/pit_pele_eng_test.aln --link-exe build/pit-pele-eng-test" \
	  --test-cmd "./build/pit-pele-eng-test" \
	  --json build/pit_pele_eng_report.json \
	  --md build/pit_pele_eng_report.md

py-pit:
	mkdir -p runs/pit
	$(PYTHON) tools/py_pit.py --repo . --target verify.py \
	  --test-cmd "$(PYTHON) -m unittest tests/test_verify_paths.py tests/test_verify_formats.py" \
	  --jobs 4 --k-runs 1 --min-score-bps "$(PY_PIT_MIN_SCORE)" \
	  --json-out runs/pit/py_pit_verify.json --md-out runs/pit/py_pit_verify.md

codegraph:
	@printf '{"type":"prompt","message":"/graph audit"}\n' | "$(ALIEN_HARNESS)" --mode rpc --workspace . --db /tmp/pele-cg-make-db | grep text_end; rm -rf /tmp/pele-cg-make-db

improve-audit:
	bash scripts/run-auto-improve.sh --mode audit

improve-dry:
	bash scripts/run-auto-improve.sh --mode evolve-dry

clean:
	rm -rf build runs/pit
