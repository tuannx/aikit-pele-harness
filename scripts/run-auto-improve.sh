#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
#
# Local autonomous self-improvement runner for aikit-pele-harness.
# Unites alien-harness + alienlang/alien gates + TTHE/vACT/oss-maintainer-agent/herdr-jev + PIT.
#
# Usage:
#   bash scripts/run-auto-improve.sh --mode audit
#   bash scripts/run-auto-improve.sh --mode evolve-dry
#   GEMINI_API_KEY=... bash scripts/run-auto-improve.sh --mode evolve-live --max-rounds 2
# Kill switch: touch ~/.pele-improve-kill  OR  PELE_IMPROVE_KILL=1
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-${REPO_ROOT}/.venv/bin/python}"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="python3"
fi
export PATH="${HOME}/.local/bin:${HOME}/.alien/bin:${PATH}"
if [[ -d /Library/Developer/CommandLineTools ]] && ! xcrun --version >/dev/null 2>&1; then
  export DEVELOPER_DIR=/Library/Developer/CommandLineTools
fi

cd "${REPO_ROOT}"
exec "${PYTHON_BIN}" "${REPO_ROOT}/tools/auto_improve.py" "$@"
