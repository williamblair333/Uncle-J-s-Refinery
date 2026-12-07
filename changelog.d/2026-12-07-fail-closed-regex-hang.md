## 2026-12-07 — Fail-closed tool: no more regex hang, and the installer reports a failure

`scripts/hooks_fail_closed.py` read its own wrapper with a regular expression that backtracked exponentially on any hook command starting `[ -f <path> ]` that isn't a wrapper, such as dcup's. Run on a real settings file, `--apply` spun for 17 minutes and changed nothing. The expression is now linear, the tool stops itself after 30 seconds, and `install-reliability.sh` runs it under a 60-second timeout, checks its exit code, and ends with an error when it fails.

The time limit applies only when the tool runs from the command line.
