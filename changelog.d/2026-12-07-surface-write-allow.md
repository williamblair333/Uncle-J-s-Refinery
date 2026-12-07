## 2026-12-07 — Bash surface guard: allow test and scratch writes it can resolve (q63 item 4)

- The Bash surface guard now resolves each command's write targets first. When every target is a repo test module, an approved test fixture, scratch space under `/tmp`, or `~/qf-drop`, the command is allowed. When a target resolves to a hook, script, feature, protected file or the pre-mortem token, it is denied, even where the old text patterns missed it. Anything the resolver can't follow gets exactly the old verdict.
- Commands the resolver doesn't know (`git`, `grep`, `timeout`, `ls`…) no longer stop it, unless their own words match an old write pattern or they can run other code (shells, interpreters, `env`, `sudo`, `xargs`). Words holding `` ` `` or `$(`, and `ln`, are never followed.
