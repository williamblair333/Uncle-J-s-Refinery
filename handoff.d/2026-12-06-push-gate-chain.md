## 2026-12-06 — push in its own Bash call (q69)

- Run refresh/merge/preflight in one Bash call and `git push` in the next (a `cd` before the push is fine). Check preflight's own exit code, never through a pipe. Follow-up idea: a real git pre-push hook so script-driven pushes are gated too.
