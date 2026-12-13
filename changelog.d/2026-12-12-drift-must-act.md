## 2026-12-12 — Drift audit: alert once per new finding; vendored check watches spore, not the canary (QF f27)

- `scripts/qf_drift_audit.py`: the nightly run marks findings that weren't in the previous run with `NEW: ` and
  remembers the set in `~/.local/state/quality-framework/alerted-findings.txt` (written by temp file + replace; never with the token in it). With
  nothing new, a "DRIFT persists: N finding(s)" line comes first. If the state can't be written, every finding
  counts as new. An OK run clears it. `--check` and `--update-baseline` don't touch it.
- `scripts/qf-drift-audit.sh`: one alert per new finding (at most 10, then a count); persistent drift and errors
  alert once, as before.
- `config/qf-drift-vendored.txt`: `spore` replaces `qf-canary/qf-restore-canary`. The canary's gate is a stub by
  design and always mismatched. Both canaries are named in a comment so nobody re-adds them.
