## 2026-12-30

- **Added:** `scripts/clean-install-gate.sh --here [BASE]` runs the clean install in a throwaway CI container, and only when an install, hook or settings file changed.
- **Fixed:** the ask_local and local_chat tests no longer read this PC's render state; 19 of them failed whenever a video was being made.
