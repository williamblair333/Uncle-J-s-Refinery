## 2026-12-14 — f11 (ci-qfgate runners)

- The live runner state copies under ~/qf-drop/stage2/review-runner-state{,-anatomy}/config.yaml and
  ~/qf-drop/stage3/figure-runner-state/config.yaml must get the same options line when the runners restart. The f11
  restart script does that; this PR changes only the tracked templates and their tests.
- Production runners: gitea-infra #45. Remaining gap: a workflow can name act-toolcache itself (lint f11a in the
  gate, and f11b in the nightly drift audit).
