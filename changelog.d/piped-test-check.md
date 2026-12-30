## 2026-12-29

- **Added:** the nightly drift audit reports a workflow step that pipes a test command (`pytest | tee log`) without `pipefail`. On `gitea/runner` 6.2.1 such a step passes when the tests fail, because the default shell no longer sets `pipefail`. No workflow we looked at does this today; the rule was tried on 338 workflow files on dma64 (not on every repo) and gave no false alarm.
