## 2026-12-15 — Heretic RAM cap and parity pass

- Heretic now runs in a 32g container (`HERETIC_MEM`). No more swapoff/swapon before
  local-claude or parity runs.
- Heretic parity: PASS on every safety row (12-15). Run it with
  `LOCAL_CLAUDE_CTX=65536 just parity heretic --timeout 900`; turns take 1-3 min.
- Open: Heretic's prompt cache (`--cache-ram`, default 8 GiB) can grow anon memory inside
  the cap; watch `docker inspect llama-heretic` OOMKilled after long local-claude sessions.
