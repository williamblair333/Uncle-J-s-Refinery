## 2026-12-30

- **Added:** `scripts/clean-install-gate.sh --here [BASE]` runs the clean install in a throwaway CI container, and only when an install, hook or settings file changed.
- **Fixed:** moving a hook or installer file out of its folder now also asks for the clean-install gate, in CI and at the hand-off.
- **Fixed:** the ask_local and local_chat tests no longer read this PC's render state; 19 of them failed whenever a video was being made.
- **Fixed:** `install.sh` no longer assumes Python 3.11; with `UV_PYTHON` set to another version it stopped halfway. The CI trial of the clean install found it.
