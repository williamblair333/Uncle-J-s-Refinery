## 2026-12-25: the wrapper test that failed under load

- Cause: the test's driver took the sign-in link from the terminal output as soon as part of it was there. Proven by reading 7 bytes at a time: the old driver hangs, the new one passes.
