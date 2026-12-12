## 2026-12-12 — QF figure workflow: pinned gate, BASE tooling, required numerals.json

- The figure workflow template takes `evidence_gate.py` from a pinned Refinery commit (`GATE_COMMIT`). The commit
  must be on main, and the file must match `GATE_SHA256`. A Refinery merge no longer changes a figure repo's
  required check without that repo's review.
- `scripts/` and `justfile` run from the PR's BASE commit, so a PR can't change what measures it. A script change
  takes effect one merge later.
- Each gated figure must track `numerals.json`, and the gate compares it with the rebuild (`--tracked-numerals`).
