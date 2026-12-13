## 2026-12-12 — QF f27: drift audit is must-act

- Why: the nightly audit said DRIFT from 12-08 to 12-12 and nobody acted. It sent the same 5-line alert every
  night, so the alerts turned into background noise. Now each new finding gets its own alert, and persistent
  drift gets one short reminder a night.
- All five 12-12 findings are explained (LOG.md 14:2x WORKER line): four required-check switch-ons, seven
  recorded runners, and the canary config error. The real gap behind the canary: spore lacks
  `evidence_gate.py` + `test_evidence_gate.py` (Refinery #667). Fixing it takes a spore re-vendor PR (manager
  break-glass); then the manager runs `--update-baseline` once.
- r2 (CI red on r1): `tests/test_doc_claims.py` flagged the bare `alerted-findings.txt` in RUNBOOKS as an
  unresolved path. Fixed by writing the full `~/.local/state/...` path. Push preflight selects tests by changed
  file, so it never ran test_doc_claims; run it by hand after any RUNBOOKS edit.
- Checked: 51 drift tests (6 new by Codex, run by me; 6 old ones expect the `NEW: ` prefix on a first run). With
  `mark_new` bypassed, the new behaviour tests fail. shellcheck is clean.
