## 2026-12-11 — QF 3.3 evidence gate (Refinery side)

`docs/quality-framework/gates/evidence_gate.py check|write --build-dir D --stem S [--manifest M]`, schema
`qf-evidence/2`. Prints one line: PASS / FAIL <field> / ERROR. Never prints file contents or part names. Not
wired into run_all.py; anatomy-lab's workflow calls it from Refinery main in the job image local/qf-figure:1.
- Scope cut on purpose: anatomy-lab `scripts/check-figure.py` (C1-C16) owns validity, watertightness (C5 per body),
  1.84 sheet rules, invention and cost. This gate owns reproducibility hashes, crossings = 0, the numeral mapping.
- Real data, memweave: two offline rebuilds give identical normalised STEP, STLs, SVG, numerals, and 100-dpi
  renders (pdftoppm 25.03.0); raw STEP/PDF bytes differ (header time, Chrome dates), hence the normalising.
- Reviews: Codex wrote v1; agy reviewed (8 findings); agy wrote v2; Codex reviewed (7 findings) and fixed. 52 tests.
- Deploy (docs/quality-framework/stage3/figure/deploy/): Gitea-only socat bridge unit (system unit, ci-qfgate,
  127.0.0.1:3000), runner config (docker_host "-", options exactly `--network none` + the qf-figure dir `:ro`),
  workflow template (judge = evidence_gate from Refinery main + check-figure from the figure repo's BASE; symlinks
  in the PR tree rejected; relay killed after fetch; build and check-figure run as an unprivileged `builder`
  with an empty environment; manifests and SOURCE.md read from git objects), lint tests (`test_figure_deploy.py`), README with the threat
  model and its residuals (vendored pre-built outputs; crossings self-reported; head-workflow content).
- Host steps outside the repo: `qf-figure-setup.sh` (William's sudo, unit hash-pinned after merge),
  `figure-runner.sh` (not yet written), image local/qf-figure:1 4bb2ee698e15 with a keeper container.
- Reviews: agy wrote the deploy dir; Codex reviewed rounds 1-2 (all findings fixed in agy rounds 2-3);
  the manager reviews round 3 in the PR.
- Round 4 (PR #652 review: manager + Codex): build, check and judge now run as three users (builder,
  checker, qfgate); builder and checker processes are killed and the checkout is made read-only before
  anything judges; scripts/ comes from BASE; python3 -E -s / -I. Gate: the STEP timestamp is masked by
  statement boundaries (a one-line HEADER works), and crossings need fig ids 1..N. The README threat
  model names the residuals (PR workflow content, replay, self-reported crossings, new invention figures).
- Round 5 (manager re-review): .git moves to ../src.git (root 0700) before the build. Later git calls use
  --git-dir, or GIT_DIR plus exact-path safe.directory for the checker. Nested .git and builder temp files
  are deleted after the build. Rollout precondition (manager decision): anatomy-lab main must require the
  qf-figure status (its .gitea/workflows/** protected-file pattern is already set).
