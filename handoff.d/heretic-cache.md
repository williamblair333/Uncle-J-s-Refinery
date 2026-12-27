## 2026-12-27: Heretic slow, swap full

- Two things were using up memory. `/tmp` is kept in memory on the main PC and held 12 GB of old test folders, and Heretic's saved-prompt cache had grown to its 8 GB default. The folders moved to disk; the cache is capped at 2 GB in `docker/llama-heretic/compose.yaml`.
- If Heretic is slow again: `free -m`, then `du -xsh /tmp/* | sort -h | tail`, then `grep RssAnon /proc/$(pgrep -x llama-server)/status` (about 4 GB is normal).
- Speed came back right after the folders moved, before the cap, and stayed while swap filled up again with idle programs. So a full swap alone doesn't explain the slowness; too little free memory for the model's pages is the likely cause, not proved.
