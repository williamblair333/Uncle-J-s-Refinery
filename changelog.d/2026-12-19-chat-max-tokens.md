## 2026-12-19 — chat page: CHAT_MAX_TOKENS and CHAT_TIMEOUT

- `scripts/local_chat/server.py` reads `CHAT_MAX_TOKENS` (reply cap, default 8192) and `CHAT_TIMEOUT` (seconds per backend call, default 600). Defaults are the old fixed values, so dma64 is unchanged.
- Why: on tc-vmh-01 the CPU model (MiniCPM5 Q3_K_S, ~7 tok/s with web context) answers in its first sentence and then repeats until the cap; 8192 tokens can't finish in 600 s, so every web-search turn timed out. With `CHAT_MAX_TOKENS=1024` a web-search turn took 135 s.
