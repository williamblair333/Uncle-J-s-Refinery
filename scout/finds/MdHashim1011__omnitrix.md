# MdHashim1011/omnitrix

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/MdHashim1011/omnitrix
- Stars: 10 (gh, 2026-11-30)
- Licence: Apache-2.0
- Last commit: 2026-11-26
- Source: discovered · Local inference and model routing (thin)

Delegate tasks from Claude Code to the AI accounts you already pay for. Claude plans the work, and omnitrix routes each task to Codex, Gemini, DeepSeek, Kimi, GLM, a local model or any OpenAI- or Anthropic-compatible API while tracking each account's usage.

## Take

Uncle J's delegate server sends work to a backend William picks by hand. It doesn't check each account's remaining quota, give code workers their own git branch, or keep per-model counts of results Claude accepted or rejected.

omnitrix is an MCP server that runs inside a Claude Code session, so Claude still plans the work and reviews results, and Uncle J stays the runtime. It sends each task to Codex, Gemini, DeepSeek, Kimi, GLM, a local Ollama model or any OpenAI- or Anthropic-compatible endpoint, based on quota left. Its report counts accepted versus rejected work for each model, which is the evidence the verifiable-task and offload_report setup already wants. It overlaps heavily with delegate (ask_agy, ask_heretic, ask_openai), so it's most useful as a source for quota-aware routing and outcome tracking to add to delegate, not as a drop-in replacement.

Risk: Most of its value depends on cloud accounts, so offline it falls back to the local-model route delegate already covers, and a second routing layer could clash with delegate's local-only refusals for anatomy-lab and secret files.

Scores: tokens 4/5, accuracy 3/5, creativity 3/5, offline 2/5
