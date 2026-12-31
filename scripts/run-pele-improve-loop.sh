#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
#
# Closed-loop PELE harness improvement runner (Measure -> Hypothesize -> Mutate -> Gate -> Keep/Revert).
# Uses alien-harness + DeepSeek API inside isolated git worktrees with hard spend cap & kill switch.
#
# Examples:
#   bash scripts/run-pele-improve-loop.sh --dry-run
#   bash scripts/run-pele-improve-loop.sh --rounds 3 --max-spend-usd 0.25
#   bash scripts/run-pele-improve-loop.sh --rounds 2 --live-bench --tasks beam-mini,diaphragm-mini
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-${REPO_ROOT}/.venv/bin/python}"
[[ -x "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

export PATH="${HOME}/.local/bin:${HOME}/.alien/bin:${PATH}"
if [[ -d /Library/Developer/CommandLineTools ]] && ! xcrun --version >/dev/null 2>&1; then
  export DEVELOPER_DIR=/Library/Developer/CommandLineTools
fi

if [[ -z "${DEEPSEEK_API_KEY:-}" ]]; then
  ENV_FILE="${HOME}/.config/aikit-pele/deepseek.env"
  if [[ -f "${ENV_FILE}" ]]; then
    # shellcheck disable=SC1090
    set -a && source "${ENV_FILE}" && set +a
  elif command -v security >/dev/null 2>&1; then
    KEY_VAL="$(security find-generic-password -s DEEPSEEK_API_KEY -w 2>/dev/null || true)"
    [[ -n "${KEY_VAL}" ]] && export DEEPSEEK_API_KEY="${KEY_VAL}"
  fi
fi

if [[ -z "${GH_TOKEN:-}" ]] && [[ -f "${HOME}/.config/aikit-pele/github.env" ]]; then
  # shellcheck disable=SC1090
  set -a && source "${HOME}/.config/aikit-pele/github.env" && set +a
fi

cd "${REPO_ROOT}"
LOCK_DIR="/tmp/pele-improve-loop.lock"
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  OLD_PID="$(cat "${LOCK_DIR}/pid" 2>/dev/null || true)"
  if [[ -n "${OLD_PID}" ]] && kill -0 "${OLD_PID}" 2>/dev/null; then
    echo "[pele-loop] skipped: another instance (pid=${OLD_PID}) is still running"
    exit 0
  fi
  rm -rf "${LOCK_DIR}"
  mkdir "${LOCK_DIR}"
fi
echo "$$" > "${LOCK_DIR}/pid"
trap 'rm -rf "${LOCK_DIR}"' EXIT

nice -n 15 "${PYTHON_BIN}" "${REPO_ROOT}/tools/pele_improve_loop.py" "$@"
