## 2027-01-01

- A hand-off started in a subfolder no longer skips the clean-install check, and a branch that removes the
  installer test is asked for a pass of that test, not of the easier first-run gate.
- The health check's report on big state files works on Windows, which has no `fcntl`.
