## 2026-12-27: qfx3 end-to-end test no longer loses its last line

- A test that runs a wrapper with `exec > >(tee ...)` on a pty must start it from a shell that stays open and wait for the wrapper's new DONE line in the log. Started directly, the wrapper is the session leader and its exit can kill `tee`.
