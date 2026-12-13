## 2026-12-12 — QF f26 layer a: invention pre-push hook (code only, not installed)

- Why a local hook: Gitea's push mirror runs `git push --mirror --force` on every sync, sync_on_commit included,
  so any pushed branch reaches the outside host before CI. A CI gate only detects (layer b, separate PR).
- Tests `tests/test_invention_prepush.py`: 23 pass, real `git push` through the installed hook against temp bare
  remotes. Review fix: Codex's draft read `mirrors.txt` only from the pushed tip, so a branch emptying it got
  past; it now also reads `refs/remotes/<remote>/main`. 2 tests red on the draft.
- Install (manager, after merge): `python3 scripts/invention_prepush_install.py install /opt/proj/anatomy-lab`;
  anatomy-lab also needs `.quality/mirrors.txt` listing the live mirror (break-glass), else the hook never fires.
- Residual: `--no-verify`, or a clone without the hook (e.g. William's own). Step 1 of invention work stays
  "remove the mirror and empty mirrors.txt by break-glass".
