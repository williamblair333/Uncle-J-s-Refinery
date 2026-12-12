## 2026-12-12 — QF 3.5 step 1a: action guard (code only, not installed)

`hooks/guardrails/action-guard.py` blocks outbound actions from anatomy-lab sessions and overwrites of approved
sheets from any session. Rules A1-A4 and the install steps are in docs/RUNBOOKS.md "Action guard".

- Tests: `tests/test_action_guard.py`, `tests/test_action_guard_install.py`. Red-on-old checked for the lab-move
  (`cd`/`git -C`) fix, the unparseable-shell fallback, the upload host allowlist and option-value URL skipping.
- 7-day replay (`scripts/action_guard_bench.py`, with the push-hosts file): 19,042 calls, 7 denies, all intended
  (3 A1 reads of the publisher, 4 A3 curl uploads whose URL is a shell variable). Before the shell fallback the
  hook denied 259 ordinary commands with unbalanced quotes; that's fixed and pinned by tests.
- Next: install through the manager (`python3 scripts/action_guard_install.py install`, restart sessions), then
  install.sh / doctor wiring like the invention guard, then step 1b, the qf-approver log service.
- Limit: a Python script, `eval` or a URL built at run time gets past it. It narrows habits, not a sandbox.
