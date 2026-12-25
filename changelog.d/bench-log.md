- `scripts/hook_bench.py`: a replay no longer writes `delete-guard`, `publish-guard`, `answer-first` or
  `approval-gate` lines into the real logs, and no longer runs `preflight-gate`, which started each
  project's real push checks.
