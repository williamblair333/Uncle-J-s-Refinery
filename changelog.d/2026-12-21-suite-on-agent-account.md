## 2026-12-21 — the test suite means something on the agent account

- Tests no longer inherit an agent session's hook log. Before, 22 guard tests failed, and every run wrote its fake
  blocks into the live `hook-blocks.log`.
- `first_run_gate.py --check` writes `/tmp/first-run-gate-check-<uid>.json`, so two accounts don't share one file.
- Tests that need PyYAML in the system `python3`, an unpatched `scan-commit.sh`, or a readable langfuse template
  check for exactly that, and name what's missing when they skip.
