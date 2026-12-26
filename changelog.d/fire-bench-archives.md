## 2026-12-26

- `guard_fire_bench.py` and `workaround_seq_report.py replay` now read the rotated refusal logs too, and the bench warns when the log starts later than the period asked for. The bench also covers `stall-guard` and `credential-guard`.
- The real-terminal test of `qfbg` runs it from a shell, as a person does; it failed now and then because the last line of output was lost.
- `stall_guard.py` imported `shlex` twice.
