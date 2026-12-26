## 2026-12-25

- The stall guard refuses a commit, push, merge or PR that hangs on a hidden result, such as `pytest | tail -1 && git commit`. A pipe reports only its last command, so the commit went ahead even when the tests failed; a pipe hid a failure in this repo on 2026-11-01, and mtw2 merged a red test that way on 2026-11-05. The refusal names the fix: put `set -o pipefail;` in front. Replayed over the last 45 days of real commands (74,006), it stops 387.
