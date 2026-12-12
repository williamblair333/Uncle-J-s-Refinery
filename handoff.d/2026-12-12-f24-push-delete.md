## 2026-12-12 — QF f24: push gate and branch deletes

- The push-runs-tests gate now lets merged-branch deletes through; unmerged ones are refused. Codex wrote it;
  the worker read the diff, ran the 84 preflight tests, and red-checked the merged check (unmerged test fails with
  it off).
- After merge: delete the leftover merged branches (docs/rubric-two-part, feat/repo-hygiene, docs/defer-bar-to-qf
  and the 12-12 qf/* branches) with `git push origin --delete ...`, which the gate now checks one by one.
