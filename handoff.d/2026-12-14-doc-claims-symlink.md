## 2026-12-14 — doc_claims symlink fallback

- Found by the QF worker: a worktree with a linked .venv failed test_real_repo_doc_claims on an ignored state/ claim.
  A linked .venv is environment (CI builds one); state/ must never be mirrored into a worktree for a gate.
