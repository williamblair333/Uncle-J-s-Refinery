## 2026-12-29

- **Fixed:** `test_v3_long_line_is_fast` measures CPU time instead of clock time. On a busy PC it took 2.95 s against a limit of 2 s and turned an unrelated PR's CI red; alone it takes 0.25 s.
