## 2026-12-14 — QF f6 run 1 prep

- The poll syncs only on a live stack its runner owns (work dir + .venv), so the f6 move of #2 + #3 to agent (run 2)
  can't silently stop live upgrades. r2: ownership instead of a hard-coded "bill" (other hosts, successor).
- Staging (manager 12-14): run 1 = #6 dream to uj-notify + clone re-pin + dream-pull; run 2 = agent clone/credentials,
  then #2 + #3 + #4; run 3 = gateway; later = scout. The sudo scripts live outside git in ~/qf-drop/council/ (manager
  review, then William runs them). Plan: council/headless-jobs-plan.md "Update 2026-12-14".
