## 2026-12-13 — qf-approve snapshot accepts relative Actions status URLs

- `scripts/qf_approver/snapshot.py`: Gitea writes an Actions status target_url relative (`/bill/anatomy-lab/actions/runs/N/...`),
  so every snapshot was refused "gate PASS not from CI" (proof row 3, 12-13). Relative or absolute URLs under this repo's
  `actions/runs/` count; another repo, a scheme-relative URL or a `..` segment is still refused.
