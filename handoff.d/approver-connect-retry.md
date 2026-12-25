## 2026-12-25: approver round-trip test no longer races the service

- Only the test changed. With a one-second pause put between bind and listen, the old test fails and the new one passes.
