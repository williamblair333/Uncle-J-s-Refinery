## 2026-12-12 — QF 3.5: qf-approve snapshot

- Manager decisions 15:25: CI-made status rule, merged PR + same tree, git archive from main, never replace,
  approved/ gitignored in anatomy-lab (separate anatomy-lab PR) and added to the invention roots for all figures.
- Creator probe (manager OK, canary only): a status POSTed with the bill token shows creator=bill, and target_url
  is stored as given (forgeable), so the rule requires both an empty creator and the actions-run URL. LOG 15:2x.
- Written by the worker (Codex refused the brief as local_only because it named anatomy-lab paths; the snapshot
  unit tests were then delegated without them). Checked: 374 pass on a real host. Red checks: approved roots
  renamed -> 3 read-denial tests fail; creator rule off -> both creator cases fail.
- Merge order: this PR and #692 both edit config/invention-roots.txt and RUNBOOKS (different lines); whichever
  lands second merges main in.
