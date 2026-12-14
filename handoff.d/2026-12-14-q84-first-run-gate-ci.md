## 2026-12-14 — q84

- The PR's own CI run is the live proof: the first-run-gate job must PASS there. If it reports BLOCKED "CI=true",
  the runner doesn't set CI and the guard needs another signal (e.g. GITEA_ACTIONS).
- Residual: job image mx-25 != brief image; network=none isn't enforced in --here. STANDARDS clean-machine-gate
  can move once main's run is green.
- r2 lesson (worker): the clean-machine job failed on the gate's own dependency. Test the gate itself with
  its imports hidden, not only the project it checks.
