## 2026-12-28: a qfwatch test that failed under load

- `test_a_claude_that_dies_after_its_transcript_is_not_up` runs the tick inside the test and lets the
  fake claude die during the watcher's settling wait, instead of after a fixed time.
- `test_a_quick_exit_is_not_a_live_session` still uses a fixed 0.8 seconds. It passed 52 of 52 runs
  under the load that broke the other one, so it was left alone; the same change would fit it.
