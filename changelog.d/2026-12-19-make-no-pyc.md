- make_qfbg.py / make_qfmc.py: set `sys.dont_write_bytecode` before importing, so a build never writes `.pyc` into
  the checkout it then requires clean. The first ~/qfbg build needed `PYTHONDONTWRITEBYTECODE=1`; a test now builds
  both in a fresh checkout without it.
