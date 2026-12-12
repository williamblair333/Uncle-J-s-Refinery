## 2026-12-12 — QF 3.4 reviewer call in; anatomy-lab wiring next

- `recheck.py check` is the job's reviewer step (N only). Next is the anatomy-lab side:
  - the evidence-gate PR: tracked `numerals.json` + rebuild compare, per-view labels in checks.json, the exploded-FIG
    rules, each with a fault test;
  - then `recheck.yml` (break-glass), `.quality/recheck.toml`, `just recheck-log`;
  - then the live probe that bill can't read or append `/var/lib/ci-qfgate/qf-review/recheck.jsonl`.
