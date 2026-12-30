## 2026-12-29: CI runners are on gitea/runner 6.2.1

- `tests/test_qfmc_real_gitea.py` needs `gitea/runner:6.2.1` and `local/mx-runner:25` locally; without them that test skips.
- On 6.2.1 a workflow step without its own `shell:` runs with `bash -e`, not with `pipefail` as on 2.2.0. A failing test piped into another command (`pytest | tee log`) would pass. Put `set -o pipefail` in such a step. No workflow we looked at has one today; one repo was not looked at.
