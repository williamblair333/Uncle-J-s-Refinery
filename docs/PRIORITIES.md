# Priorities: what to research and build next

This is the order of work outside the quality framework (QF). It covers every open item in
`ROADMAP.md` (In Progress and Planned) and `docs/research-later.md`. QF was finished on
2026-12-22 (`docs/quality-framework/PLAN.md`), so this list now comes first. QF's follow-up work,
starting with secret scanner tuning, runs beside it.

Last ranked: 2026-12-12 (William and Claude).

## How to use this file

- **Status reports** show the top five ranked items and anything whose trigger has fired.
- **New item?** Rank it in the same session it arrives, using the rules at the bottom. Put
  it in the right list here and file its details in ROADMAP or research-later as before.
- **Item done?** Move it to Done in ROADMAP or research-later, delete it here, and check
  whether the next item still deserves its place.

## Standing goal: the engineering bar

A Torvalds/Stallman-level reviewer should call every project "decent engineering". The rubric is
in `docs/ENGINEERING-BAR.md`. **The quality framework (QF) owns this work** since 2026-12-12: the
rubric is the software pack's published-standards source, `just hygiene` is one of the pack's
checks, and the tier retrofit, the XP skill and the prior-work gate are Stage 4 items (QF BACKLOG
f15, f16). This list doesn't schedule it. Send new pieces to the QF manager. Every other item is
still held to that bar as it gets built.

## Ranked: work top-down

1. **Cut the context used at every launch.** A new session here starts at about 70,000 tokens
   (measured 2026-12-23), and a manager resume adds 44,000 to 68,000 more by its tenth model call,
   mostly command output. Cheapest first: a shorter resume routine, then unused skills, then
   rarely used MCP servers, then the memory index. William picks the cuts to skills and servers.
   Done when both numbers are measured again and are lower, with nothing he uses lost.
   *(Added 2026-12-23 at William's request.)*
2. **Engineering bar: done here, now QF's.** The calibration, the rubric split and
   `just hygiene` were done on 2026-12-12 (#673, #675, #677). Per-repo fixes, tiers and the XP
   umbrella skill belong to QF Stage 4. Nothing here until QF hands a piece back.
3. **Delegation sized to each model.** One capability card per model: context size read live,
   speed, privacy, and accuracy measured by task type on a bench. A planner then cuts XP
   stories to fit the card. A piece that fails its check is split smaller or moved up the
   ladder (Heretic, then agy or Codex, then Claude). Build the bench first.
   Baseline, seven days to 2026-12-22: 376 of 502 calls came back (Codex 225 of 231, agy 129 of
   242). That counts replies, not right answers, which is why the bench comes first.
   Done 2026-12-23: the bench (`just delegate-bench`) and first cards for Codex, Heretic and
   two Gemini models (`docs/DELEGATION-CARDS.md`). The planner is `just delegate-plan`.
   Next: the models not measured yet, then use it on real work and count what comes back right.
   *(research-later: XP skill, design skill and delegation, third part.)*
4. **Local models using the Uncle J tools, Heretic first.** Give Heretic the retrieval stack
   so briefs don't have to carry everything. Then answer the long-context question: how far
   can its context stretch before quality drops, measured on recall, not on "it loads".
   *(research-later: Local LLMs using the tools; Heretic on the whole stack with 1M context.)*
5. **Watched-run helper.** One script for commands William runs himself, so he never pastes
   output and the session knows when the command ends and whether it failed. Also check
   whether the Gitea `.api-token` was meant to become read-only. Same goal, added 2026-12-13:
   all Telegram work from the CLI as just recipes: create, maintain and delete bots, plus the
   daily chores (chat id, token check, test send, token rotation), so nothing needs the phone or
   a long one-liner pasted over SSH. Bot lifecycle needs a user-account client talking to
   BotFather; weigh holding that session on disk.
   *(research-later: One shared "watched run" helper; Telegram from the command line.)*
6. **Why Heretic can't see past chats.** Small. Find out whether its chat-history search is a
   real tool reading the wrong store, or a made-up lookup. A made-up tool call is an
   accuracy problem, not only a missing feature. *(research-later.)*
7. **Finish the SearXNG move to Autark.** The workstation's SearXNG is blocked by most
   engines. The Autark instance is live; the chat page, its CA and one prompt line still
   point at the old one. *(ROADMAP: SearXNG is blocked from this IP.)*
8. **Tool-catalog reminder, measured first.** Count in transcripts how often a session wrote
   a new script when a catalog tool already did the job. Build the once-per-session
   reminder only if that count says so. *(ROADMAP: Search the tool catalog.)*
9. **Hallucination watcher for the digest.** Its trigger has fired: the weekly digest exists.
   Start with exact string checks and no model. Every number, name and URL in a summary must
   appear in the source. *(research-later.)*
10. **GEPA on one hook.** Evolve one hook's wording on half the hook labels and score it on
   the other half. Comes after item 8, which tells us which hooks earn their place.
   *(research-later: LLM-driven evolution, the non-game half.)*
11. **Small guard and test fixes.** Use these as filler work, or hand them to a QF worker:
    session-edit-guard's `/tmp` false positive, the dma64-only delete-guard test failure,
    surface-write-guard not seeing shell variables, and a search-count cap for agy web
    sweeps. Two more were found 2026-12-12: the push-runs-tests gate treats `git push --delete`
    of a merged branch as a code push (two merged remote branches are left: docs/rubric-two-part,
    feat/repo-hygiene), and `gitea_pr.py merge-when-ready` waits silently on a PR whose CI has
    already failed instead of exiting with the failure. *(ROADMAP, four items; the last two are
    from this session.)*
12. **Skills across projects.** After the QF Stage 4 skill inventory decides which skills
    survive. Prefer looking skills up on demand to loading every project's skills
    everywhere, because each loaded skill costs context in every session.
    *(ROADMAP: Projects reach each other's skills.)*
13. **Better image models.** Rank it higher when a book project next needs images.
    *(research-later.)*
14. **Thinking chain: meta-question rate.** The outcome metric that STANDARDS.md ranks #2.
    *(ROADMAP: Thinking chain.)*
15. **vectorfall and Manifold-Augmented Graph Embedding.** Judge them only against the
    recall bench numbers. Low priority. *(research-later.)*
16. **A local model sized to each install.** Opt-in step in the installer that shortlists a
    model for the machine (llmfit or whichllm), measures it with llama-bench, and installs it
    on approval. Research only for now (William 12-18: no tokens this week). Builds on items
    3 and 4. *(research-later.)*

## Waiting on a trigger

- **Local 125B model:** RAM of at least 120 GiB. `scripts/ram_revisit.sh` warns at session
  start.
- **LLM evolution for games:** a fast copy of the game exists.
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
