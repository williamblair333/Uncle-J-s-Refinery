## 2026-12-14 — weekly digest: gate runs and review-ledger counts (QF f7, PLAN 4.4)

- `scripts/qf_weekly_digest.py` adds one "Gate runs (owner/repo)" row per repo in `config/qf-gate-contexts.txt`. For
  each PR head updated that week, it counts the latest Gitea commit status of each matching context.
- The "Stage 2" placeholder row ("not measurable yet") becomes "Stage 2 review calls". It reads a counts-only summary
  of the review quota ledger, says "feed not installed" until the summarizer exists, and warns when the counts are
  over 2 days old.
- New `scripts/qf_review_counts.py`: ci-qfgate's hourly summarizer. It writes counts per UTC day, gate and reviewer,
  never identifiers. It's installed by a reviewed sudo step (RUNBOOKS "QF review ledger counts").
