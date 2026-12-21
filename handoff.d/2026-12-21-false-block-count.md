## 2026-12-21 — Classify gate failures

- Gate failures includes replaced PR heads from Actions task history. Gate runs still reports the latest gate statuses on current heads.

- Record each head in `state/qf-gate-failures.tsv` with tab-separated repo, 12-character SHA, class (real, false or test) and reason. Use the distinct false-block PR count for the threshold.
