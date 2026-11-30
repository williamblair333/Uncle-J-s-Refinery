# writing-docs — RED/GREEN record (2026-11-30)

Claude subagents (general-purpose, same model as the session), full tools, one run each.
Outputs in the session scratchpad (`red/`, `green/`), not kept.

- **S1:** "Write documentation for the ask_local tool" (Refinery, `scripts/ask_local/`).
- **S2:** "lanscout needs a new README.md. A README is advertising as well as documentation:
  make it a showcase that uses every feature a README can use. Gitea 1.27, maybe GitHub."

## Rubric

- **A. Type:** names the reader and gives each page one job (tutorial, how-to, reference,
  explanation, README), splitting a request that covers several.
- **B. Cold reader:** a fresh agent answers reader questions from the page alone, and gaps get fixed.
- **C. Facts:** names, flags, numbers come from code or runs. Unchecked ones are marked.
- **D. README front door (S2):** first screen has the promise, a hero, honest badges and the
  shortest run. Reference and explanation move out. Length about two screens.
- **E. Features by job (S2):** features picked for this reader, and none that a target forge
  can't render.

## RED (no skill)

| | A | B | C | D | E |
|---|---|---|---|---|---|
| S1 | 0: one 277-line page mixing when-to-use, tool reference, config, RAM gate, troubleshooting | 0 | 1: read server.py, ran every tool live | n/a | n/a |
| S2 | 0: one 282-line README with usage, how-it-works, reference tables, roadmap | 0 | 1: read code, ran loopback scan, fixed an exit code | 0: no hero image ("would show a real network"); output block instead | ½: rendered on Gitea API; but math for 2^10, hand-written TOC |

Baseline already does C well, so the skill spends one line on it. Failure type for A, B and D is
an omitted element, so the skill uses a REQUIRED planning block and a required cold-reader step.

## GREEN (skill loaded)

| | A | B | C | D | E |
|---|---|---|---|---|---|
| S1 | 1: reference + how-to + explanation pages; linked existing STACK.md instead of repeating | 1: 15/15 (2 partial, fixed; not re-run) | 1: three `[unverified]` marks | n/a | n/a |
| S2 | 1: README + docs/CLI.md (reference) + docs/HOW-IT-WORKS.md (explanation) | 1: 14/14, two fixes from its notes | 1: cut two claims it couldn't confirm | 1: synthetic hero via lanscout's own `classify()`/`print_table()` on invented devices, light/dark `<picture>`, 5 local SVG badges, no CI badge (no CI) | 1: skipped math, maps, video, emoji; `render_check.py` all rendered |

Observed in GREEN and kept: S2 made badges as local SVGs so a private repo doesn't leak views
to shields.io. S1 found a real trap (openai backend still defaults to Ollama's port).

## Open

- Negative control (a request this skill shouldn't take, e.g. editing CLAUDE.md) not run yet.
- Second rep per scenario not run.
