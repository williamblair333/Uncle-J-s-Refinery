## 2026-12-16 — q96: Refinery leaves the gate-contexts config

- `config/qf-gate-contexts.txt` no longer lists `bill/Uncle-J-s-Refinery`. Refinery runs only `ci.yml` (`CI / *`
  statuses), and Gitea doesn't require any status check on its main. The `QF gate B / *` line came from 930d9a8f and
  never matched a real run, so the weekly digest printed "0 runs" for a gate that doesn't exist.
- Refinery gets QF gate B in Stage 4 (PLAN.md freeze). The PR that adds its `qf-gate.yml` adds the line back.
  `tests/test_qf_gate_contexts_config.py` fails while Refinery is listed without that workflow.
- The break-glass audit's changed-gate check never fired for Refinery anyway, because it matches gate-B contexts only.
