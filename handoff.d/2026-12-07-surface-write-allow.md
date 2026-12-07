## 2026-12-07 — Surface-write guard target scan (q63 item 4)

- `hooks/pre-mortem-guard/write-targets.bash` returns 0 (allow), 4 (definite surface target: deny), or 1/2/3 (unsupported, unresolvable, lost context: the legacy scan decides). Only 0 and 4 change a verdict.
- Evidence: A/B on 3000 real Bash calls, main vs branch: 3 allow→deny (all copy `.sh` files into a repo folder, real surface writes main missed) and 1 deny→allow (a heredoc append to a test file). Round 2 had 66 allow→deny, because it denied whenever it couldn't resolve a target.
- Labelled replay of 47 guard fires: FALSE blocks 26/36 (main 28/36), TRUE kept 9/10 (same as main; 2G069 missed by both). Most remaining FALSE samples are stored truncated or `cd` into folders that no longer exist, so the replay can't show them; the shapes are covered by tests in `tests/test_surface_write_guard.py`.
- Open gap, same on main: `ln -s <repo>/scripts $S/l; echo y > $S/l/a.txt` is allowed (no surface extension, and `ln` sends it to the legacy scan).
