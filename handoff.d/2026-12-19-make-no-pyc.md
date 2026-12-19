- 2026-12-19 make_qfbg/make_qfmc no longer need `PYTHONDONTWRITEBYTECODE=1`; any future make_* that imports a repo
  module must set `sys.dont_write_bytecode = True` before the import (test_make_builds_in_a_fresh_checkout_*).
