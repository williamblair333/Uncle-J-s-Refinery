## 2026-12-09 — Heretic swapped to Qwen4-35B-A3B Uncensored

- **Live:** Heretic (:8090) runs Qwen4-35B-A3B Uncensored on llama.cpp b13119, MTP depth 1. Eval results (private): `review/2026-12-09-qwen4-eval/`. Harness was in the session scratchpad; the JSON/logs there have every reply.
- **Watch:** shared GPU mode is ~2.5x slower than with Qwen3.6 (11.3 vs 29.4 tok/s). If Klarheit's shared mode comes back into regular use, re-measure, or try `--n-cpu-moe` / `-ot per_layer_token_embd=CPU` with `--fit off` (llama.cpp #33943 says `--fit` aborts when `-ot` is set).
- **Don't:** raise `--spec-draft-n-max` above 1 while `-np` can be 2 (llama.cpp #33673, CUDA crash).
- **Rollback:** revert this PR's compose change and re-download Qwen3.6 with the pinned command in git history of docs/LOCAL-AI.md (revision 4c221070). The Qwen3.6 and RVN Qwen3.8-27B files were deleted after the swap was verified.
- **Open, William's call:** DeepSeek V4.1 (`/opt/models/gguf/dsv41-*`, 111 GB) is still on disk; the tune-or-drop decision is open.
- **Side findings, not fixed:** `delegate_status` reported Heretic "up" while its container was stopped (skillforge hit this 12-09 ~06:45). `freeplay restore` can't bring back a container that `just heretic down` removed (compose down); it had to be recreated with `just heretic up -d`.
