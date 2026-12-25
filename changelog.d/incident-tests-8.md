## 2026-12-25

- Two past incidents have a regression test (`tests/test_past_incidents_8.py`): every `uv sync` in a script must keep the packages installed by hand, and the installer must not use the `uv pip download` command that uv removed. Two more are linked to tests that already cover them. 46 incidents are still open.
- The health check's /tmp warning no longer says some folders can't be read when one only vanished while it was counting. This also made its test fail now and then.
