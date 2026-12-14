## 2026-12-14 — first-run gate runs in CI on a fresh container (QF q84)

- `first_run_gate.py --here`: the same install / core task / expect checks, run in the current throwaway CI
  container on a `git archive` copy of HEAD (no docker). Refuses unless FIRST_RUN_GATE_THROWAWAY=1, CI=true and
  /.dockerenv are all present. Reports `mode: here`, the OS it ran on, and an `image_differs` warning.
- New CI job `first-run-gate` (ci.yml, protected: merges by break-glass). The install/expect logic is shared with
  the docker path (`run_stages`).
- r2 (CI run 2247): the job image has no PyYAML, so the gate died on `import yaml`. Without PyYAML it now reads
  the verify block with a stdlib parser for the subset briefs use; anything else is BLOCKED. Tested equal to
  PyYAML on every tracked brief, and run in a subprocess with yaml unimportable.
