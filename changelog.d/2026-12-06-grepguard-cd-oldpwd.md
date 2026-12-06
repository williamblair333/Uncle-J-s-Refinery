## 2026-12-06 — grep-guard: cd before a loop, and OLDPWD (q67)

- **Fixed (pre-existing):** a relative loop list after `cd /tmp` was resolved against the session dir, not the new one, so a `../`-path into the repo read source unseen; `$OLDPWD` after a `cd` wasn't tracked either. Lists now resolve against every cwd the guard tracks, and cd/pushd/popd set OLDPWD (unknown when the old dir is). 15 cases, 9 red on main. Replay of 3,000 real Bash calls: 0 changed.
