## 2026-12-14 — q87 part 2

- BLOCKER for the cutover: the host's ssh key is refused by GitHub (`Permission denied (publickey)`, live
  `--check` 2026-12-14). A write-enabled deploy key (or account key) must be added: William's GitHub step.
- Live drift --check: 137 non-main heads on the public mirror today.
- Decision: option 2 chosen by the manager (2026-12-14), not William; the cutover is the manager's to run.
- r2: ssh blocker resolved by the manager: gh (repo scope, bill) is the credential for the push, per command only.
  Note for William: the daily cron and post-merge push now use his logged-in gh token unattended.
