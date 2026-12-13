## 2026-12-10 — QF Stage 2 review: no docker in jobs

- Found while planning the qf-review runner: the #637 template ran a nested `docker run` in the job, which needs
  the ci-qfgate daemon socket inside the job. A head-edited qf-voice workflow could then control the daemon that
  runs spore/at7b/canary gate jobs. Manager ruled design B.
- B: `review.py` runs in the job container (`exec python3 -I -B in/.quality/review/review.py ...`); the runner
  config (`deploy/runner-config.yaml`) mounts only `/var/lib/ci-qfgate/qf-review` at `/run/qf-review`
  (socket + ledger). Gives up the inner `--network none`; README says why that's acceptable.
- Invariant, enforced by `deploy/test_deploy.py`: the daemon socket never enters a job.
- Next: re-vendor into qf-voice #8, register runner `qf-review-voice` (copy of spore-gate/runner.sh with this
  config), then the bench. First bench check: the job's root can open the 0600 socket.
