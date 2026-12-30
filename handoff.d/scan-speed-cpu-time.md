## 2026-12-29: a speed test that failed under load

- `tests/test_workaround_scan.py::test_v3_long_line_is_fast` uses `time.process_time()` now. The other speed tests start another program or check a hook's real time limit, so they keep clock time.
