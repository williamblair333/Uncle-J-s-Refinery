# Research later

Topics William flagged to look into when there's room. Newest first. When one is researched,
move it to the bottom under **Done** with a one-line verdict and a link to the write-up.
The order of work is in `docs/PRIORITIES.md`; rank a new topic there when you add it here.

- **One watcher that restarts any session before its context is full** (added 2026-12-28,
  William). On 2026-12-28 a worker session that had run for three days compacted, because only
  the manager session had a watcher that restarts it. That watcher (`qfwatch`) is being extended
  with an option for the worker. The later step is to make it generic: any session, several at
  once, and other LLM tools (Codex, agy, a local model). Questions: how to read the context level
  of a tool that has no status line, what a handoff must hold when the model wrote none, how to
  start and close each kind of session, how to watch a session of another Unix user, and what
  exists already (tmux session managers, agent supervisors) before building. Start from what the
  manager and worker version teaches.

- **A local model sized to each Uncle J install** (added 2026-12-18, William, on tc-vmh-01).
  Every Uncle J install that goes out should consider a local LLM that fits the machine it runs
  on and, if the user approves, install it. dma64's lineup (Heretic, its quants, its GPU) won't
  suit someone else's hardware, budget, privacy needs or OS. Questions: where in `install.sh`
  this belongs (an opt-in step with a clear "skip"), how to pick the model (hardware detection
  plus a quality ranking, then a short real benchmark before committing), which runtime to
  install (llama.cpp CPU/Vulkan/CUDA, Ollama), and how the delegate MCP then finds it. A first
  look on 2026-12-18 at llmfit (AlexsJones/llmfit) and whichllm on tc-vmh-01 (CPU, 2 GB Radeon):
  llmfit is the best-engineered (static binary, JSON/REST) but doubled the RAM bandwidth
  (63 vs ~34 GB/s) and ranked junk community uploads first; whichllm ranked better models but
  made speed claims above the bandwidth ceiling. So: use a tool for the shortlist, measure with
  llama-bench before recommending. Write-up: `review/alternatives/2026-12-18-llmfit.md` (on
  tc-vmh-01, gitignored). Related: PRIORITIES items 3 and 4 (capability cards, local models).

- **Telegram from the command line, as `just` recipes** (added 2026-12-13). Setting up the QF
  approval bot took William several phone and terminal round trips: BotFather `/newbot`, pasting
  the token in vim, `/start`, a long getUpdates one-liner he couldn't copy-paste over SSH and tmux.
  Goal (William): ALL Telegram work from the CLI, through just recipes. The daily chores are built (`just telegram`, 2026-12-29); creating and deleting bots isn't. Since
  2026-04-03 Telegram's managed bots can do that without a user login: see docs/RUNBOOKS.md, Telegram bots. That
  covers the whole bot lifecycle (create, rename, set description/commands/picture, rotate the
  token, delete) and day-to-day upkeep (find a chat id, check a token with getMe, send a test
  message, list updates and webhooks, list which bots exist and which service uses each). Tokens
  stay in root- or user-only files, never on a command line. Lifecycle steps go through BotFather,
  which only takes chat messages, so they need a user-account client (MTProto, e.g. Telethon,
  logged in once as William) that talks to BotFather from the CLI. Weigh that against holding a
  full user-account session on disk (where it lives, who can read it, how to revoke it). Covers
  every bot we run: the gateway bot, the qf-approver bot, and any new one. Related: the
  "watched run" helper below.

- **Private download experiment** (added 2026-12-11). Parked. Research write-up and open
  questions are in the gitignored private folder (`review/`, see the 12-11 memory note).
  This repo is mirrored publicly, so details stay out of this file.

- **Why Heretic can't see past conversations** (added 2026-12-11). In the chat page at
  `localhost:8090`, the sidebar lists older chats ("Chat 12/9/2026", the Godot port; "hello";
  "test"). Asked about them, Heretic said its chat-history search finds only the current
  conversation, even for keywords from those chats. It blamed index lag, another account, or
  a browser/server storage split. Find out what it actually searched: a real tool, one that
  reads another store than the sidebar's, or nothing at all (a made-up lookup). Then decide
  how past chats should reach it, e.g. the sidebar's own store, or the memweave corpus.
  - **Answered 2026-12-23: the tool is real and reads the right place.** The page has a built-in
    `search_chats` that searches the sidebar's own chats, kept in the browser, and leaves out the
    current one unless asked. In a clean headless Chrome on the same build (b13119), Heretic called it from a
    second chat and found the fact told to it in the first. The failure noted on 12-11 didn't come back, so its cause
    isn't known. The chats live in one browser at one address: `127.0.0.1:8090` and
    `localhost:8090` don't share them. If it happens again, open the "Searched" step in the
    reply: it shows what was searched and what came back.

- **One shared "watched run" helper for commands William runs himself** (added 2026-12-10,
  from the mafski session). Goal: William never pastes output, and the session knows the
  moment his command ends and whether it failed. Today each project rolls its own: the QF
  manager skills append `<cmd> >> william-run.log 2>&1; echo "=== TAG rc=$?"` to a fixed
  QF path and lean on a Monitor that expires after ~30 min; other projects use
  `cmd | tee -a watcher.log`, which can't tell "finished" from "hung or at a prompt" and
  reports tee's exit code, so a failure reads as success. mafski's
  `~/.claude/scripts/watched-run.sh ID cmd...` (user-level, in no repo) tees to
  `~/.cache/claude-watched/ID.log`, writes the exit code to `ID.rc` last (tmp + mv), and
  clears a stale `ID.rc` itself because the delete guard stops the session doing it; the
  session waits with a background `until [ -f ID.rc ]` loop under `timeout 7200`.
  - **Where it lives:** a stack script (`scripts/`), installed to `~/.local/bin`, named in
    CLAUDE.md's operating rules, and replacing the QF-only pattern in the manager skills.
  - **Open points:** prompts that need a TTY (sudo, `gh auth login`) under `tee`; IDs that
    collide across sessions; the 2-hour wait cap; a log that may capture secrets.
  - **Side finding:** `/opt/proj/gitea/.api-token` is read-only now (PR create returned
    `required=[write:repository]`), so sessions that can't read `~/.git-credentials` can't
    open PRs. Settled 2026-12-23: read-only fits, since QF removed bill's Gitea write on
    2026-12-19 and PRs go through `scripts/agit_handoff.py`.

- **Local LLMs using the Uncle J tools the way Claude does** (added 2026-12-10). Today
  Claude gets the retrieval stack (jcodemunch, jdocmunch, jdatamunch, memweave, serena,
  duckdb, context7), the delegate tools, the routing policy in CLAUDE.md, skills and hooks.
  Local models (Heretic, the Ollama models, ask_local's model) get none of it, so every brief
  has to carry everything. Goal: any local model can use the same tools and follows the same
  rules, so work can move down the delegation ladder without losing accuracy.
  - **Harness:** `just local-claude` (#439) runs Claude Code on Heretic, so MCP servers,
    skills and hooks load there already. Check which tools actually work and which break:
    tool-call format, malformed arguments, schema size eating the 32k window. Compare other
    MCP-capable harnesses that run local models, and whether ask_heretic itself should call
    tools.
  - **Fit the tools to a small model:** tool-tier narrowing (jcodemunch `set_tool_tier` /
    `plan_turn` `model=`) for local model ids; a short routing policy instead of the full
    CLAUDE.md; compact result formats (MUNCH) so answers fit the window.
  - **Rules still enforced:** hooks are model-blind, so check they fire the same under a
    local model (pre-mortem, preflight gates, delete guard, self-check). A rule only written
    in prose is followed less often by a small model.
  - **Measure it:** a bench of real tasks scored per model on picking the right tool, valid
    arguments, reading results correctly (absence contract, `degraded` vs `absent`) and the
    final answer. That score feeds the capability cards in the XP/design entry below.
  - **Ties:** the Codex sandbox can't reach loopback, so the same bench should show what Codex
    can and can't reach too.

- **Heretic on the whole Uncle J stack, with a 1M-token context** (added 2026-12-09).
  Heretic serves 32,768 tokens per slot, 2 slots (`:8090/props`, 2026-12-09). It also can't use
  the retrieval stack, so every brief has to carry everything it needs. Two questions:
  - **Full stack:** Heretic is the first test case for the next entry (local LLMs using the
    Uncle J tools the way Claude does).
  - **1M context:** the model was trained for 1,048,576 tokens, so it needs no rope or YaRN scaling.
    Measured 2026-12-27: every planted fact found at 120,000 tokens, first answer after 4.5 minutes. What does the KV cache cost at 128k, 256k and 1M with
    llama.cpp KV quantization? Limits: 12 GB VRAM, 46 GB RAM. Bench long-context recall
    (needle tests plus a real repo-sized task), not just "it loads". If 1M can't fit, find
    the largest size that keeps quality and speed usable, and say whether more RAM changes it
    (a RAM upgrade to 128 GB is already the trigger for revisiting bigger models).

- **An XP skill, a design skill and delegation sized to each model** (added 2026-12-09).
  Came from reviewing a pasted "autonomous-xp" skill draft (2026-12-09 session).
  - **XP skill:** keep the draft's precedence list, baseline-before-editing step and outcome
    labels (VERIFIED / PARTIALLY VERIFIED / INCOMPLETE / BLOCKED). Add what makes it extreme
    programming: continuous integration as small PRs merged on green, pairing through a second
    model (Codex or agy as navigator writing the failing test or reviewing each green step),
    customer acceptance criteria written as runnable tests first, a fast-feedback budget
    (ties to the slowest-loop-first skill), and sustainable pace as context/quota budget
    (ties to remind-session-end). Swap its long approval list for a short list of hard stops
    (deletes, force pushes, secrets, migrations, sudo); the rest conflicts with PR auto-open,
    merge-approval-carries and just-do-it. State the exception to XP's collective ownership
    (project sessions own their repos). Make it the umbrella that decides when superpowers
    TDD, systematic-debugging and verification-before-completion run, not a competitor that
    fires on every task. Needs a baseline and passing run (`skills-red-green` standard).
  - **Design skill:** Beck's four rules of simple design (passes the tests, shows intent, no
    duplication, fewest parts) in place of the draft's loose §9; refactoring as ongoing
    design; test-first as a design check; a shared system metaphor; spikes for design
    questions. Add what XP lacks: interface and data-contract guardrails, short decision
    records. Main aim: code with clean edges, because that is what lets work be cut small
    enough for small models.
  - **Delegation sized to the model:** one capability card per model (context size read live
    the way `scripts/ask_local/server.py` `_discover_context_tokens` and `local-claude.sh`
    `slot_ctx` already do; measured strengths by task type from a bench; speed; privacy).
    A planner cuts work to fit the card on four limits: tokens (aim for about half the
    window), steps (one decision per task for small models), reach (Heretic can't browse, so
    the brief inlines everything) and measured reliability. The unit is an XP story with its
    acceptance test. A chunk that fails its check is split smaller or moved up the ladder
    (Heretic, then agy/Codex, then Claude). Build on `ask_agy_packet`, ask_local's chunking
    and the verifiable-task skill.
  - Build all three together, product brief first.

- **Better image generation and editing models** (added 2026-12-09). Heretic just moved to a
  newer, clearly better text model (Qwen4, `review/2026-12-09-qwen4-eval/`); the image side
  hasn't had the same check. Today ComfyUI makes images with z-image-turbo and FLUX 3 Klein,
  edits them with FLUX 3 Klein, FLUX.2 klein (edit-only) and Qwen-Image-Edit-2511, and makes
  video with Wan 2.2 (docs/STACK.md). Known gaps: Qwen-Image-Edit duplicated
  or added characters in 3 of 5 Idritzia scenes and mostly missed the actions (HANDOFF
  2026-11-19). Run an alternatives scan, then bench the best candidates the same way: a fixed
  prompt set (with reference images for edits), identity kept, character count right, action
  done, seconds per image, peak VRAM and RAM. Limits: 12 GB VRAM, 46 GB RAM, and a license
  that allows selling books (Qwen Image 2.1 and Zen Image Edit were ruled out as
  non-commercial on 2026-11-16).

- **LLM-driven evolution: OpenEvolve, ShinkaEvolve, GEPA, Nevergrad** (added 2026-11-30).
  These came out of the game-playing research: the LLM writes strategy code, and a fast copy
  of the game scores each version in thousands of games. Every one of these tools makes
  variants, scores them and keeps the winners. They help only where a cheap, automatic score
  exists, and they game any score that can be gamed, so every run needs a held-out set.
  - **Games:** ShinkaEvolve first (Apache-2.0, 1.6k stars, sample-efficient by its own
    claim, ships a 2048-game example; mutations can run through Codex via `headless/codex@…`,
    agy not checked). OpenEvolve (Apache-2.0, 7.9k stars) is the fallback. Blocked until the
    fast game copy exists; the real game manages 10–20 games a day.
  - **Everything else:** GEPA (MIT, 7.6k stars) evolves text (prompts, skills, hook wording,
    delegate briefs) and reads failure traces to pick changes. Our replay benches are ready
    scores. Nevergrad (MIT, 4.2k stars, no LLM) tunes numbers: retrieval weights, hook
    thresholds, a game copy's fitted formulas.
  - **First test, dropped 2026-12-28:** GEPA on one hook's wording, scored with
    `scripts/hook_bench.py` on `bench/hook-labels.jsonl`. The labels say whether a hook should have
    fired, not whether its wording worked, so they give every wording the same score.
  - Stars as of 2026-11-30 (`gh api`). Full comparison on dma64 only:
    `review/alternatives/2026-11-30-llm-evolutionary-optimizers.md`.

- **[DONE 2026-12-08, found 2026-12-12] A chat room for all the LLM sessions** (added 2026-11-19). Built as the agent chat room in the gitignored state folder. William wants
  Claude sessions (Uncle J, write-well, the project sessions), agy, Heretic and
  other models to talk in one room when he asks them to. Today, `SendMessage`
  connects local Claude sessions in pairs. agy and Heretic are outside those
  conversations, and there's no shared transcript. Could an existing multi-agent
  chat tool fit, such as an MCP server or a Matrix or IRC room with bots? Or is
  a simple room built on the delegate server enough? Decide who gets to speak
  and how to stop the models from replying to each other forever.

- **Local 125B agent model, once the machine has 128 GB RAM** (added 2026-11-04). Shelved
  at 46 GB. The only 125B model that fit was Strata's Qwen3.8-Flash-Next-GSQ-RCO **IQ1_M**.
  Under Claude Code it answered 0/5 bench tasks (context). Nobody has shown
  that it can hit the ~40 t/s goal on a 12 GB card.
  The model to beat was Heretic (then Qwen3.6-35B-A3B; Qwen4 since 2026-12-09) under Pi. It scored
  **15/40 vs agy's 31/40** on the same tasks. The judges scored the answers
  without knowing which model produced them (`/opt/docker/strata/bench/NOTES.md`, `run_pi.sh`).
  With 128 GB: an IQ3_S-or-better quant at 128k under Pi, uncensored via the refusal
  direction (`--cvec-mode project`). Test it with `run_pi.sh` and keep it only if it clearly
  beats 15/40. The Strata setup is still in place (`/opt/docker/strata`, image
  `strata:0.2.9-src`). The IQ1_M weights were removed 2026-11-04.
  Earlier scans are in `review/alternatives/2026-11-03-strata-avalon.md` and
  `…-agent-harness.md`. **Trigger:** `scripts/ram_revisit.sh` prints a healthcheck
  warning, shown at each session start, once MemTotal is ≥ 120 GiB. Below that it
  stays quiet.

- **Hallucination watcher for the digest** (added 2026-11-02). The referee (a
  second-opinion review by a different model) reviewed it in
  `review/2026-11-02-hallucination-watcher-review.md` (gitignored). Wait until
  a digest written by a model exists (the weekly QF digest is counts from a
  script). Start with exact string checks that use no model. Every
  number, name, and URL in a summary must appear in the source. Use the digest's
  fixture week, a set of sample inputs, to measure the errors those checks miss.
  Add one small model (TinyLettuce or HHEM) to catch only those errors. Lynx 8B
  is CC-BY-NC-4.0.

## Done

- **vectorfall** (researched 2026-12-29). Not for us. [VectorFall](https://github.com/ahtx/vectorfall)
  is a GPU lab of many small algorithms that agents reach over MCP. Its passage search is BM25, word
  ranking like the docs search we have, so it can't lift the recall bench. It is also
  non-commercial only (PolyForm). Read from its source and not run.
- **Manifold-Augmented Graph Embedding** (researched 2026-12-29). Not for us.
  [MAGE](https://arxiv.org/abs/2610.37409) recommends shop items. It needs pictures of the items and
  records of what people bought together, and was tested on Amazon data only. Code and notes have neither.
