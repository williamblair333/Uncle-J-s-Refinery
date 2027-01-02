## 2027-01-02: three small repairs from a second look at merged changes

- `restore_parked` in `scripts/gpu_watch.py` calls `comfy_job.py --restore-parked` when `state/comfy-parked.json` exists; a job that still runs is left alone.
- `tests/test_pr_gate_guard.py` is the first test that runs `pr-gate-guard.sh`. Settings with a `$(...)` that has spaces in it, in front of `gh pr create`, still pass unseen.
