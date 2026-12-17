## 2026-12-17 — Gateway ready to run as agent (QF X2a)

- The gateway now takes `UJ_SECRETS_FILE` and `QF_TELEGRAM_WORK_ROOT`, so it can run as agent from
  `~/uj-runner` without dirtying that checkout. The X2a root run file moves the cron line.
- Open: q125 makes an unset `QF_TELEGRAM_WORK_ROOT` fail closed, once X2a's check-run passes.
- Until X2a lands, stack-alert approve taps don't reach agent's poller. Bill's gateway writes the
  callback under `/opt/proj`. Do upgrades by hand.
- Review fixes landed on #776: a set `UJ_SECRETS_FILE` must be a trusted regular file; symlinks under the work root are refused for promote.
- #776 round 3: elevated agents are checked before getUpdates; the secrets directory must be trusted.
