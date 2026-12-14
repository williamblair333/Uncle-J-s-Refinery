## 2026-12-14 — first-run gate runs in CI on a fresh container (QF q84)

- `first_run_gate.py --here`: the same install / core task / expect checks, run in the current throwaway CI
  container on a `git archive` copy of HEAD (no docker). Refuses unless FIRST_RUN_GATE_THROWAWAY=1, CI=true and
  /.dockerenv are all present. Reports `mode: here`, the OS it ran on, and an `image_differs` warning.
- New CI job `first-run-gate` (ci.yml, protected: merges by break-glass). The install/expect logic is shared with
  the docker path (`run_stages`).
