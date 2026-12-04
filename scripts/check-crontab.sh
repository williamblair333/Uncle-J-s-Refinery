#!/usr/bin/env bash
# check-crontab.sh: can this user write a crontab? Read-only check; prints OK or the exact fix, exit 0/1.
#
# A user's `crontab -` needs a crontab binary that is setgid (Debian/Ubuntu: group crontab, to write the spool
# under /var/spool/cron) or setuid root (cronie: Fedora, Arch). A restored machine can lose that bit:
# tc-vmh-02 (2026-12-01) had /usr/bin/crontab root:root without setgid, so install.sh died at its first cron
# job with "/var/spool/cron/: mkstemp: Permission denied" and skipped every later step.
# Testing by writing would change the user's crontab, so this checks the binary instead.
#
# Usage: check-crontab.sh            (CRONTAB_BIN overrides the binary, for tests)
set -uo pipefail
bin="${CRONTAB_BIN:-$(command -v crontab 2>/dev/null || true)}"
if [[ -z "$bin" || ! -x "$bin" ]]; then
  echo "    !!  crontab not installed: install cron (Debian/Ubuntu: sudo apt-get install -y cron)" >&2
  exit 1
fi
if [[ "$(id -u)" -eq 0 ]]; then
  echo "    OK  crontab usable (running as root)"
  exit 0
fi
if [[ -g "$bin" || -u "$bin" ]]; then
  echo "    OK  crontab usable ($bin is $(stat -c '%A %U:%G' "$bin" 2>/dev/null || echo setgid/setuid))"
  exit 0
fi
echo "    !!  $bin is neither setgid nor setuid ($(stat -c '%A %U:%G' "$bin" 2>/dev/null)): crontab - will fail with" >&2
echo "        'mkstemp: Permission denied'. Fix (Debian/Ubuntu): sudo chgrp crontab $bin && sudo chmod g+s $bin" >&2
exit 1
