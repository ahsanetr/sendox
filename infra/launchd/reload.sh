#!/usr/bin/env bash
# Restart the processes that cannot reload themselves.
set -euo pipefail
for svc in worker beat; do
  launchctl kickstart -k "gui/$UID/online.sendox.$svc" 2>/dev/null || true
done
printf '%s restarted worker and beat after a source change\n' "$(date '+%F %T')"
