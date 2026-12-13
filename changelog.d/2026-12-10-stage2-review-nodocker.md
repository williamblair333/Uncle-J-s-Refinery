- **Changed:** QF Stage 2 review template (`stage2/review/deploy/qf-review.yml`) runs `review.py` directly in the
  job container instead of a nested `docker run`, so the docker daemon socket never enters a job (a PR runs its
  own HEAD workflow, and the daemon is shared with gate B jobs). New `deploy/runner-config.yaml` for the
  `qf-review-voice` runner: one mount, `/var/lib/ci-qfgate/qf-review` at `/run/qf-review`. `test_deploy.py` lints
  the invariant (no docker in the workflow, no extra containers/volumes, runner mounts only that dir). 97 tests.
