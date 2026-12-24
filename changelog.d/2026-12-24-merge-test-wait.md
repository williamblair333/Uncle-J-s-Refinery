## 2026-12-24: the merge bot test waits for Gitea

- **Fixed:** `test_default_branch_with_another_name_on_real_gitea` failed at random. It adds branch protection and then expects a merge at once, but Gitea can call the PR unmergeable for a moment after that change. The test now waits. The merge bot is unchanged: it skips such a PR.
