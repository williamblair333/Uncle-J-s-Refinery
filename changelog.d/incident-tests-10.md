## 2026-12-25

- Four more past incidents have a regression test (`tests/test_past_incidents_10.py`): the LoRA dataset folder is mounted writable, every GPU service asks for the GPU the way that survives a systemd reload, and `just waiting` flags a repo whose origin is still GitHub (that one covers two incidents). Three more are linked to a test that already existed: a refused agy command, code search running an older version than its index, and blocked search engines. 34 incidents are still open.
