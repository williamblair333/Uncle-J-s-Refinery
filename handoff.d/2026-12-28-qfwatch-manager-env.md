## 2026-12-28: the manager's window says it is watched

- Every target in `config/qfwatch.json` needs `QFWATCH_TARGET` with its own name in `window_env`,
  or its session gets the "tell William" text at 70% and no PreCompact backstop. A test checks it.
- The hook itself still has to be in the account's settings: `qfsession.py check-hook` says so.
