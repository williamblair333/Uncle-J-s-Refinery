## 2026-12-14 — QF review and figure runners: per-job tool cache (QF f11)

- The Stage 2 qf-review runner config and the Stage 3 qf-figure runner config add `--tmpfs /opt/hostedtoolcache:exec`
  to `container.options`. act_runner v2.2.0 mounts the named volume `act-toolcache` into every job, and every job on
  the ci-qfgate daemon shared it (qf-voice reviews, anatomy reviews, figure jobs). The gate-B and canary runners
  already had the tmpfs.
- `test_deploy.py` and `test_figure_deploy.py` keep their exact allowlists, now with the tmpfs. Both fail on the old
  configs.
- This takes effect only when those runners restart with the new config (QF f11 restart script).
