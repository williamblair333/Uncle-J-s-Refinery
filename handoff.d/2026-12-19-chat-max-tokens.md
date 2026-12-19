## 2026-12-19 — tc-vmh-01 chat page, reached from dma64

- Run on tc-vmh-01: `ASK_LOCAL_URL=http://127.0.0.1:8096 SEARXNG_URL=https://search.home.arpa CHAT_MAX_TOKENS=1024 just chat --port 18091`. Port 18091 (not 8091) because the page only accepts a Host/Origin of its own port, and dma64's browser reaches it via a tunnel on local 18091: `ssh -N -L 18091:127.0.0.1:18091 -L 18096:127.0.0.1:8096 bill@tc-vmh-01`. It isn't a service yet; it stops with the session that started it.
- Autark SearXNG (`https://search.home.arpa`) works from tc-vmh-01 with the CA already trusted.
- Open: (1) the model doesn't stop after answering (repeats to the cap): try a repeat penalty or another quant; (2) web search sends the whole message as the query, so results are weak (a dictionary page for "most"); a short query rewrite before SearXNG would help; (3) SEARX_URL's default is still the workstation's blocked `127.0.0.1:8086` (PRIORITIES #7).
- **Correction to the install-model-fit entry above (#821):** it says to try `ask_codex` before skipping it. Wrong: Codex is off by William's decision of 2026-12-18; ask him before using it, whatever `delegate_status` shows.
