# Emmimal/memory-decay-engine

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/Emmimal/memory-decay-engine
- Stars: 12 (gh, 2026-12-27)
- Licence: MIT
- Last commit: 2026-07-25
- Source: eval

A pure-Python, zero-dependency memory decay engine for AI agent context — implements Ebbinghaus forgetting-curve retention with usage-based reinforcement, benchmarked against naive recency-window pruning.

## Evaluation

Verdict: **reject**

This is a small, offline, stdlib-only Python research demo. It scores items in an agent's memory with an Ebbinghaus forgetting curve, where each use of an item extends how long it is kept, and compares that against a plain recency window. It would fit as a script, but it is not a backend: there is no persistence or source of truth, and it does not deal with multiple processes or crashes. It replaces nothing memweave does, because memweave searches durable notes and never evicts them. The perfect 1.000 vs 0.000 result follows from how the test was built: the simulator itself schedules spaced recalls, and the README says the advantage disappears when there is no recall. The hard part, deciding what counts as a real recall, is left out. The useful idea, a usage-reinforced decay score, is a few dozen lines that Uncle J could write itself as a reranking signal, so adopting the repo isn't worth it.

### Trial sketch

In a scratch directory, run the repo's sanity and benchmark scripts. Then feed the engine a replay of real memweave hits from recent session transcripts, counting a note as recalled when it was cited in a session answer. Use its retention score to rerank memweave results and compare against the current order on a recall-benchmark set. Measure recall accuracy and tokens injected per session, and confirm it runs with the network off.

### Risks

- Results come only from synthetic sessions whose recall schedule is scripted in, so they say nothing about real use
- Detecting a real recall is left out, and that is where the real difficulty lies
- Defaults are tuned to one session shape and token footprint is approximated by item count
- No persistence or concurrency story, and a single-author demo with no visible community
