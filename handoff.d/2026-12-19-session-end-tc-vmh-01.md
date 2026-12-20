## 2026-12-19 — session end (tc-vmh-01): chat page fixed, model swapped

**Done** (merged: #821 install model-fit step, #831 sandbox-run standalone uv, #832 chat cap/timeout knobs, #837 think-cap error + date line, #774 uv.lock):
- tc-vmh-01 chat page is now the user unit `local-chat.service` (127.0.0.1:18091; ASK_LOCAL_URL :8096, SEARXNG search.home.arpa, CHAT_MAX_TOKENS 1024). William reaches it through a dma64 tunnel on 18091 (and 18096 for the model).
- llama-small now runs MiniCPM5-15B-A2.5B Uncensored **i1-Q5_K_M** with `--repeat-penalty 1.15 --repeat-last-n 256` (host-only `docker/llama-small/compose.override.yaml`). Bench through the page's `chat()`: Q3_K_S looped to the cap and was wrong; Q5_K_M stopped at 108–373 tokens with right answers (~10 tok/s); LFM2.5-24B Uncensored reasoned past the cap. The unused Q3_K_S and LFM2.5 files were deleted at William's request.

**Next session:**
1. model-fit prints whichllm's own rank numbers, so a run whose top 4 were dropped starts at "#5". Renumber, or say why.
2. Build the `just watched <command>` helper (PRIORITIES #5), promised to William this session.
3. Make search.home.arpa the default SEARXNG_URL (PRIORITIES #7). Web search sends the whole message as the query, so add a query rewrite.
4. agy's code tier is exhausted until 2026-12-21 10:10 UTC. After that, re-measure offload (PRIORITIES #1). Codex stays off (William).
