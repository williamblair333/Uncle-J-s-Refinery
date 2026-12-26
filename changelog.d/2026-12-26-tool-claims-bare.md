## 2026-12-26

- `tests/test_tool_claims.py` now checks `bench/tool-claims.toml` itself (no duplicate or empty entry, every sentence still in its document, every pattern valid) on machines without the munch packages too. There the only test that read the file was skipped.
