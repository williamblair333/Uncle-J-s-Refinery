## 2026-12-22 — The local model comes back after a crash or power cut

`gpu_watch.py --cron` (every 5 minutes) now starts `llama-heretic` again when a crash took it down (exit 255 or 128). Docker's own restart can run before the GPU is ready and then gives up; the model was once down about 40 hours that way. It tries three times per boot, then sends one Telegram message. A deliberate stop is left alone, and it waits while a game or a render has the GPU.

Also fixed: cron's PATH lacks `~/.local/bin`, so this job never found `freeplay` and its "is a game open?" check always said no.
