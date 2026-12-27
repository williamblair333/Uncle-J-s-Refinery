## 2026-12-27

- Test fix: `test_the_built_wrapper_end_to_end` (qfx3) failed about one run in three because the terminal closed with the wrapper and could kill `tee` before the `=== DONE` line was out. The test now starts the wrapper from a shell that stays open, as the qfbg test already does.
