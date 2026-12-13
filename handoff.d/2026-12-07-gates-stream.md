## 2026-12-07 — Running floor gates in containerized CI

Use fast_tests.py prefetch with the base config and base lock to populate the wheel cache. Pass the same cache directory and --stream to the test gate when the Docker daemon cannot see the job’s filesystem. Commit a waiver after the code commit it covers and obtain Bill’s approval on the new head.

For round two, pass the reviewed commit's full SHA as `--head-sha` to the fast-test gate and pass it with `--repo-dir` to prefetch PR wheels.

Round 2 also adds `[fast_tests] git_init`: a fresh one-commit repo of the streamed tree inside the sandbox, for suites that need a git checkout (spore).
