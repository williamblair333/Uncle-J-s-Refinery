# Priorities: what to research and build next

This is the order of work outside the quality framework (QF). It covers every open item in
`ROADMAP.md` (In Progress and Planned) and `docs/research-later.md`. QF's planned steps were done
on 2026-12-22 (`docs/quality-framework/PLAN.md`), but its goal isn't met yet, so that work goes on
under item 2.

Last ranked: 2026-12-12 (William and Claude).

## How to use this file

- **Status reports** show the top five ranked items and anything whose trigger has fired.
- **New item?** Rank it in the same session it arrives, using the rules at the bottom. Put
  it in the right list here and file its details in ROADMAP or research-later as before.
- **Item done?** Move it to Done in ROADMAP or research-later, delete it here, and check
  whether the next item still deserves its place.

## Standing goal: the standard

Any project can be handed to an AI and the result trusted without William policing it. The standard
is in `docs/ENGINEERING-BAR.md`; it replaced the scored engineering bar on 2026-12-24. The quality
framework closed on 2026-12-22 without reaching the goal, so it's scheduled here (item 2).

## Ranked: work top-down

1. **Cut the context used at every launch. Met 2026-12-27.** A new session here started at about 70,000 tokens
   (measured 2026-12-23), and a manager resume adds 44,000 to 68,000 more by its tenth model call,
   mostly command output. Cheapest first: a shorter resume routine, then unused skills, then
   rarely used MCP servers, then the memory index. William picks the cuts to skills and servers.
   Done when both numbers are measured again and are lower, with nothing he uses lost.
   Measured 2026-12-25: a resume now adds about 26,000 (one session), after the handoff file was
   cut from 28 KB to 7. A new session starts at about 66,600. It was 61,700 until four research
   connectors were added on 2026-12-24.
   Measured 2026-12-27 on the last 28 manager sessions: a new session started at 60,150 to 61,600, the latest
   at 60,150, and the first ten calls added 23,000 to 54,000, median 36,000. The four research connectors are
   no longer loaded. Further cuts are William's choice of connectors and servers.
   *(Added 2026-12-23 at William's request.)*
2. **The standard: finish the Refinery.** The trial of the new way of working ended 2026-12-24: stop, no
   gain over plain test-first (`docs/ENGINEERING-BAR.md`). Now the Refinery is finished completely, then
   the other projects in the order given there. Its rank is William's to set (2026-12-24).
3. **Delegation sized to each model. Built** (2026-12-27). One capability card per model: context size read live,
   speed, privacy, and accuracy measured by task type on a bench. A planner then cuts XP
   stories to fit the card. A piece that fails its check is split smaller or moved up the
   ladder (Heretic, then agy or Codex, then Claude). Build the bench first.
   Baseline, seven days to 2026-12-22: 376 of 502 calls came back (Codex 225 of 231, agy 129 of
   242). That counts replies, not right answers, which is why the bench comes first.
   Done 2026-12-23: the bench (`just delegate-bench`) and first cards for Codex, Heretic and
   two Gemini models (`docs/DELEGATION-CARDS.md`). The planner is `just delegate-plan`.
   Counted on real work, seven days to 2026-12-26: 271 calls, 223 replies. The caller checked 128
   and recorded a verdict; 94 were right. Codex replied to 160 of 161 and was right in 46 of 66
   checked, agy replied to 57 of 104 and was right in 46 of 56, Heretic was right in 2 of 6
   (exact quotes are its weak spot). The checked calls weren't picked at random. So agy's
   problem is getting an answer at all, and Codex's is a wrong one: check Codex's findings first.
   The planner now weighs these verdicts too (2026-12-26). Sessions rarely run it, though the
   verifiable-task skill names it. That costs little: the routing `ask_agy` uses by itself already
   picks models that do well on real work (code 11 of 14 right, reviews 15 of 19).
   Done 2026-12-27: Gemini Flash (Hydrogen, medium) got all 28 bench questions right. Helium and Carbon got the four
   harder reviews right too, more slowly. The bench can't tell the Gemini models apart any more, so the
   other settings stay unmeasured. On real calls checked by then
   (Hydrogen 21 of 25 right, Neon medium 14 of 14), two of Hydrogen's four misses were skipped
   steps: quotes that weren't word for word, and tests that passed without the fix. The other two were a wrong fix
   and an overlooked step. The caller's check caught all four. Asked cold for a check on such jobs, Gemini Flash named
   the right one for each, with or without the verifiable-task skill, so the skill stays as it is. Nothing is left to
   build here; what remains is recording a verdict after each check.
   *(research-later: XP skill, design skill and delegation, third part.)*
4. **Local models using the Uncle J tools, Heretic first.** Give Heretic the retrieval stack
   so briefs don't have to carry everything. The long-context question is answered up to 120,000
   tokens (2026-12-27): it found every planted fact (`docs/DELEGATION-CARDS.md`), and the wait for the
   first answer, 4.5 minutes, is the limit. Not tested: longer texts, and reasoning over a long one.
   Measured the same day on this repository's docs: Heretic picks the right file from one search far
   more often than the search ranks it first (14 of 29 questions against 7), but it answered only 4
   of 10 questions from what it picked, mostly because the search had missed the right section. It
   made nothing up. Measured again on 2026-12-28, with docs search also matching by meaning: the right
   file first for 20 of 29, and 9 of 10 questions answered right. On 20 new questions that Gemini wrote
   from random sections it got 12 right and said "not found" to the other 8. It also refused all 12 that
   have no answer. Still nothing made up, but 12 of 20 isn't clearly more than half, so no tool yet. Search
   is the limit: for 5 of the 8 misses the right section wasn't in the first 15 results. Measure again
   after the next improvement to docs search.
   *(research-later: Local LLMs using the tools; Heretic on the whole stack with 1M context.)*
5. **Watched-run helper: built 2026-12-23** (`just watched-run`), and named in CLAUDE.md
   for every command William is handed. Same goal: all Telegram work from the command line, added 2026-12-13.
   **The daily chores are built** (2026-12-29, `just telegram`): list and check the bots, find a chat id, send a
   test, store a new token. Creating a bot waits until one is needed: new bots are rare, and Telegram's way of doing
   it (a "manager" bot, no user session on disk) needs a setting in BotFather that only William can switch on.
   Deleting one stays in BotFather. How: `docs/RUNBOOKS.md`, Telegram bots.
   *(research-later: One shared "watched run" helper; Telegram from the command line.)*
6. **GEPA on one hook. Dropped as written 2026-12-28:** the plan was to evolve a hook's wording on half the
   hook labels and score it on the other half, but those labels can't score wording. Each says whether the
   hook should have fired on an event, and `scripts/hook_bench.py` keys a fire by the event alone, so every
   wording gets the same score. Scoring wording means replaying a turn with the message in it and judging what
   the model does next. Build that only when a hook is measured to fire rightly and be ignored.
   *(research-later: LLM-driven evolution, the non-game half.)*
7. **A search-count cap for agy web sweeps. Dropped 2026-12-27:** 6 of 48 web runs hit their time limit on
   12-01 to 12-22, and none of the 11 since. The step cap stops the longest. *(ROADMAP.)*
8. **Skills across projects.** After the QF Stage 4 skill inventory decides which skills
    survive. Prefer looking skills up on demand to loading every project's skills
    everywhere, because each loaded skill costs context in every session.
    *(ROADMAP: Projects reach each other's skills.)*
9. **Better image models.** Rank it higher when a book project next needs images.
    *(research-later.)*
10. **Thinking chain: meta-question rate. Built** (`just meta-questions`, and a line in Monday's report).
    It counts William's "why did I have to ask" questions. Per session in the eight weeks to 2026-12-27:
    0.08, 0.01, 0.13, 0.15, 0.09, 0.03, 0.05, 0.03. The tool calls that flat: lower lately, not yet a proven drop.
    *(ROADMAP: Thinking chain.)*
11. **vectorfall and Manifold-Augmented Graph Embedding. Dropped 2026-12-29:** the first has the word
    ranking we already use, the second needs shopping records. *(research-later, Done.)*
12. **A local model sized to each install.** Opt-in step in the installer that shortlists a
    model for the machine (llmfit or whichllm), measures it with llama-bench, and installs it
    on approval. Research only for now (William 12-18: no tokens this week). Builds on items
    3 and 4. *(research-later.)*

## Waiting on a trigger

- **Creating Telegram bots from the command line:** the next time a bot is needed (item 5).
- **Local 125B model:** RAM of at least 120 GiB. `scripts/ram_revisit.sh` warns at session
  start.
- **LLM evolution for games:** a fast copy of the game exists.
- **Hallucination watcher for the digest:** a digest written by a model exists. The weekly QF
  digest doesn't count: a script builds it from counts, so it can't invent anything.
  *(research-later.)*
- **Ollama retires:** Klarheit's trials stop pinning the 9B. Klarheit itself is low priority.

## Waiting on William

- Logout forensics: pick from the four options.
- REA in Docker: "build it".
- Large-model splitter ("bigprint"): go-ahead.
- Buddy accounts: a phone number for the buddy.
- Gitea repo creation for sessions: token scope or a click per repo.
- Upstream defender bug: whether to file it.

## Parked

These are parked by William ("later" or "stow"), or by this ranking:

- Circuit-board engine.
- Jarvis track.
- One front door to every project.
- n8n ideas.
- Multiplayer-AI viewer.
- Dictation follow-ups.
- OpenAI backend for delegate.
- One watcher that restarts any session, of any LLM tool, before its context is full. Notes:
  `docs/research-later.md`.
- Remote comms. William now uses Remote Control, so ask whether anything more is still
  wanted before building.
- Private download experiment. Its notes are in the gitignored `review/` folder.

## Found done while ranking (2026-12-12)

- **Chat room for all the LLM sessions:** built 2026-12-08 (`state/agent-chat`).
- **Usage % readable by Claude:** `scripts/context_pct/statusline.py` records the five-hour
  and weekly usage, and sessions see it on every prompt.

## Ranking rules (for new items)

Ask these in order:

1. **Is it QF work?** It goes to the QF backlog, not here.
2. **Does it wait on William or on an event?** List it under that heading, with its trigger.
3. **Does it serve a goal?** Score it against the four goals (token efficiency and offload,
   accuracy, offline, creativity) and the open gaps in `STANDARDS.md`. Offload work comes
   first while "Offload First" stands.
4. **Is it cheap and measurable?** Small, measurable work goes before big builds. Measure
   before building: if a bench or a count can say whether it's needed, run that first.
5. **Does it unblock another item?** Put it above the items it unblocks.
6. **Did William say "later"?** Park it until he says otherwise.
