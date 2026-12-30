#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
#
# Local autonomous self-improvement runner for aikit-pele-harness (DeepSeek API default).
# Unites alien-harness + alienlang/alien gates + TTHE/vACT/oss-maintainer-agent/herdr-jev + PIT.
#
# Usage:
#   bash scripts/run-auto-improve.sh --mode audit
#   bash scripts/run-auto-improve.sh --mode evolve-dry
#   DEEPSEEK_API_KEY=... bash scripts/run-auto-improve.sh --mode evolve-live --max-rounds 2
#   # Optional: --model deepseek-reasoner --api-dialect anthropic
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

# Optionally load DEEPSEEK_API_KEY from an operator-only file outside the repo (~/.config/aikit-pele/deepseek.env)
# or macOS Keychain item DEEPSEEK_API_KEY (never printed, never stored in git).
if [[ -z "${DEEPSEEK_API_KEY:-}" ]]; then
  ENV_FILE="${HOME}/.config/aikit-pele/deepseek.env"
  if [[ -f "${ENV_FILE}" ]]; then
    # shellcheck disable=SC1090
    set -a && source "${ENV_FILE}" && set +a
  elif command -v security >/dev/null 2>&1; then
    KEY_VAL="$(security find-generic-password -s DEEPSEEK_API_KEY -w 2>/dev/null || true)"
    if [[ -n "${KEY_VAL}" ]]; then
      export DEEPSEEK_API_KEY="${KEY_VAL}"
    fi
  fi
fi

cd "${REPO_ROOT}"
exec "${PYTHON_BIN}" "${REPO_ROOT}/tools/auto_improve.py" "$@"
