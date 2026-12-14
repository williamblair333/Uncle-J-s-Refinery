## 2026-12-14 — risk register in the nightly drift audit (QF q81)

- The register is private: `review/quality-framework/RISK-REGISTER.md` (gitignored), because its rows describe
  attack surface and docs/ mirrors publicly. `docs/RISK-REGISTER.md` holds only the format and how to use it.
- `scripts/qf_drift_audit.py` `check_risk_register()`: reports overdue reviews, unreadable rows (fields, dates,
  duplicate ids, review not after accepted) and a missing or empty register. Findings carry ids and dates only.
- RUNBOOKS "Drift audit": how to clear an overdue row by hand; "missing" is expected on a host without review/.
- Audit tests get a tmp risk register by default (a clean CI checkout has no review/); one test keeps the
  "risk register missing" path.
