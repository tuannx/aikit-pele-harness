#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
# Install local macOS launchd 6-hour autonomous audit/evolve-dry schedule for aikit-pele-harness.
# Stop anytime via kill switch (`touch ~/.pele-improve-kill`) or `launchctl bootout`.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PLIST_DST="${HOME}/Library/LaunchAgents/com.aikitllc.pele-auto-improve.plist"
MODE="${1:-evolve-dry}"

mkdir -p "${HOME}/Library/LaunchAgents"
if [[ "${MODE}" == "loop" ]]; then
  PROG_ARGS=$(cat <<ARGS
    <string>/bin/bash</string>
    <string>${REPO_ROOT}/scripts/run-pele-improve-loop.sh</string>
    <string>--rounds</string>
    <string>3</string>
    <string>--max-spend-usd</string>
    <string>0.25</string>
ARGS
)
else
  PROG_ARGS=$(cat <<ARGS
    <string>/bin/bash</string>
    <string>${REPO_ROOT}/scripts/run-auto-improve.sh</string>
    <string>--mode</string>
    <string>${MODE}</string>
ARGS
)
fi

cat > "${PLIST_DST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.aikitllc.pele-auto-improve</string>
  <key>ProgramArguments</key>
  <array>
${PROG_ARGS}
  </array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>0</integer><key>Minute</key><integer>17</integer></dict>
    <dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>17</integer></dict>
    <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>17</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>17</integer></dict>
  </array>
  <key>StandardOutPath</key>
  <string>/tmp/pele-auto-improve.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/pele-auto-improve.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF

plutil -lint "${PLIST_DST}"
UID_NUM="$(id -u)"
launchctl bootout "gui/${UID_NUM}/com.aikitllc.pele-auto-improve" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "${PLIST_DST}"
echo "[ok] installed and bootstrapped ${PLIST_DST} (mode=${MODE}, 6h schedule)"
echo "     run now : launchctl kickstart -k gui/${UID_NUM}/com.aikitllc.pele-auto-improve"
echo "     kill sw : touch ~/.pele-improve-kill"
echo "     unload  : launchctl bootout gui/${UID_NUM}/com.aikitllc.pele-auto-improve"
