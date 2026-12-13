## 2026-12-11 — PR open points to the gate that writes its report

- When PR open requires a passing clean-machine report, run `python3 features/product-quality/first_run_gate.py .` in the branch's worktree and retry. The first-run gate writes `.first-run-gate/report.json`, which PR open checks. `just install-gate` runs the clean-install check without publishing that report.
