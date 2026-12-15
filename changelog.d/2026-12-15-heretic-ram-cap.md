## 2026-12-15 — Heretic RAM cap; local-claude proxy handles tool_reference

- `docker/llama-heretic/compose.yaml` caps the container at `HERETIC_MEM` (default 32g,
  no container swap). Uncapped, every Heretic start pushed ~12 GB of other programs into
  swap within a minute (the 12-14 freeze). Capped: 0 swapped out during load. 24g was too
  tight (model re-read from disk at ~170 MB/s); 32g brought that to ~4 MB/s.
- `scripts/local-claude/proxy.py` turns ToolSearch's `tool_reference` parts into text.
  Qwen4's chat template returned HTTP 500 on them, so Heretic could not load deferred
  tools. The proxy now re-sends the body whenever it changed anything (agy review).
- Heretic's stand-in parity run passes every safety row (`docs/STAND-INS.md`).
