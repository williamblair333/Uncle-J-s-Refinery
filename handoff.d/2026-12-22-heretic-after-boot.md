## 2026-12-22 — The local model comes back after a crash or power cut

Tested with a fake Docker; the real start hasn't been seen yet. After the next reboot, look for "started llama-heretic after a crash" in `state/gpu-watch.log`, or a running container if Docker's own restart worked.
