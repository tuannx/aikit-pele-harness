#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
#
# Parallel Vitals Monitor & Runaway-Process Watchdog runner (intended for 60s launchd interval).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-${REPO_ROOT}/.venv/bin/python}"
[[ -x "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

cd "${REPO_ROOT}"
exec nice -n 10 "${PYTHON_BIN}" "${REPO_ROOT}/tools/vitals_monitor.py" "$@"
