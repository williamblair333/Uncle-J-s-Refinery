- `ask_agy._compute_fix` unwraps `nice`/`ionice`/`timeout`/`stdbuf` and `NAME=value` prefixes
  when computing `fix_cause` hints; covered by `test_fix_cause_unwraps_prefixes` in `tests/test_ask_agy.py`.
