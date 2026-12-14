## 2026-12-14 — Agent room tests under root CI

- CI runs as root and `chat.py` refuses root by design (12-08 identity decision), so the room
  tests skip as root and `test_refuses_root` asserts the refusal there instead.
