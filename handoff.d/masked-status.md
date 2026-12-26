## 2026-12-25: commits that hang on a hidden test result

- New rule `masked-status` in `hooks/discipline/stall_guard.py`. It works in every project once merged, because the hook is linked from this checkout.
- It looks only at `&&`. `pytest | tail; git commit` commits whatever the tests say, and is let through: nothing there claims the tests were checked. An `if pytest | tail; then git push; fi` isn't seen either.
- To add a test runner or a kind of publish step, extend `GATE` or `ACT` in that file and add a case to `tests/test_stall_guard.py`.
- The incident list is down to 25 without a control.
- mtw2 has its own gate for this (`merge-gate-game-smoke`, since its #445). It can stay; this one covers the other projects.
