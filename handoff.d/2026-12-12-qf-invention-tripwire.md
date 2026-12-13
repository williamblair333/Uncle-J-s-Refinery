## 2026-12-12 — QF 3.5 invention tripwire

- After merge: re-copy `qf-figure.yml` byte-exact into anatomy-lab `.gitea/workflows/qf-figure.yml`
  (break-glass). anatomy-lab main had 0 marked figures out of 4 on 12-12 (count-only check), so nothing breaks.
- Still open before the first invention figure: remove anatomy-lab's GitHub push mirror (live, sync_on_commit;
  William's step). An optional local pre-push hook in anatomy-lab would catch a misplaced figure before it leaves
  the machine.
