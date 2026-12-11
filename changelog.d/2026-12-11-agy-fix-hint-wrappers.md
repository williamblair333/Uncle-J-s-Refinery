- `scripts/ask_agy.py`: `_compute_fix` now strips leading `NAME=value` assignments and
  `nice`/`ionice`/`timeout`/`stdbuf` wrapper prefixes before picking the launcher or `cmd_spec`.
- `bats` counts as a launcher: a denied bats run now gets "add a just recipe", never "add command(bats) to allow".
  A program denied behind a wrapper (`nice -n 19 chmod ...`) still reads "denied on purpose".
