## 2026-12-16 — q120 preflight gate target

- Pushing another repo from a Refinery session: use exactly `cd /abs/path && git push ...` or
  `git -C /abs/path push ...` (plain args, nothing chained). Other shapes are still judged on this checkout, by design.
- Known gaps, not from q120 (the push regex never matches them): `git -c k=v push`, `git --no-pager push`,
  `git -C/x push`, `git "push"`, aliases, `push ... # --help`; and command_dirs resolves chained `-C` against the
  session cwd, so `git -C a -C ../g push` can miss g's config. Logged for the backlog.
