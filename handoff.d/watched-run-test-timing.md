## 2026-12-25: watched-run test timing

- `test_wait_ignores_an_old_result_and_reports_the_new_one` failed once in a full local suite run. The script is fine: the test produced its fresh result before the slow waiter had noted its start time. To see it fail on the old test, set `BASH_ENV` to a file that delays `wait` by a second without using `sleep`.
