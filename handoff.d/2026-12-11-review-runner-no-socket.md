## 2026-12-11 — QF review runner: no daemon socket in jobs

- Probe qf-voice PR #29 (run 1981): `/var/run/docker.sock` was inside qf-review job containers, because
  `container.docker_host` held a socket path (only `"-"` keeps it out). Runner taken down at once; all 26 runs
  since 12-10 were our own bench and setup PRs.
- Fix: `docker_host: "-"`, with `DOCKER_HOST` on the runner container in the operator's `review-runner.sh`;
  `test_deploy.py` red on the old config. Bring-up: runner up, then re-probe for SOCKET_ABSENT, with the
  normal reviews still giving verdicts.
- Same day: `ci-docker-prune-qfgate.timer` had removed `local/mx-runner:25` at 04:50. Restored (same ID) and
  protected with keeper containers. Gate B keeps its socket by design.
- Codex review: the lint was a denylist (a `-v=` bind of a parent dir slipped through); now an allowlist, plus container.network unset. Verified red with a planted `-v=/run:/x`.
