# Uncle J's Refinery — run `just` for this list.
# Each recipe is one line; the logic lives in the scripts it calls.
# A recipe that takes `*args` passes them with [positional-arguments] and "$@", never {{args}}: interpolated
# text goes through the shell, so an argument holding an apostrophe or a space broke it (tests/test_past_incidents.py).

# list recipes
default:
    @just --list

# agent room: just room talk | view | who | post <you> <to|all> --text "…" | wait <you> | pause | resume (features/agent-room/README.md)
[positional-arguments]
room *args:
    python3 features/agent-room/chat.py "$@"

# stand-in parity kit: just parity <claude|codex|agy|heretic> | --self-check | <client> --dry-run (docs/STAND-INS.md)
[positional-arguments]
parity *args:
    python3 features/agent-room/parity/run_parity.py "$@"

# install or repair the stack (idempotent)
[positional-arguments]
setup *args:
    ./install.sh "$@"

# install or remove Codex parity in the selected CODEX_HOME
[positional-arguments]
codex-install *args:
    ./features/codex/install.sh "$@"

# run the tests (only tests/: bare pytest also collects third-party clones in reviewed/)
[positional-arguments]
test *args:
    .venv/bin/python -m pytest -q tests "$@"

# QF finish plan: MISSING/STALE, overdue rows, today's William step (run by the QF heartbeat)
qf-finish-check:
    python3 scripts/qf_finish_check.py

# check documented repository paths and recipes
doc-claims:
    python3 scripts/doc_claims.py --baseline bench/doc-claims-baseline.txt

# compile pending changelog and handoff fragments
[positional-arguments]
changelog *args:
    python3 scripts/compile_fragments.py "$@"

# check for pending changelog and handoff fragments
[positional-arguments]
changelog-check *args:
    python3 scripts/compile_fragments.py --check "$@"

# credential scan of every tracked file: prints path:line and pattern name, never the value (read-only)
leak-scan:
    python3 scripts/tracked_leak_scan.py

# invisible-Unicode sweep of tracked files + vendored-engine drift check (read-only)
audit:
    ./scripts/jscrub/audit-repo.sh

# rotate state logs and expire old files (use --check to preview)
[positional-arguments]
rotate-state *args:
    python3 scripts/rotate_state.py "$@"

# stack health: servers, indexes, crons, skills (quick; --full adds a ~30 s smoke test)
[positional-arguments]
health *args:
    ./healthcheck.sh "$@"

lock-drift:
    python3 scripts/lock_drift.py

# bring the main checkout to origin/main; drops only a uv.lock identical to origin/main's, stops on anything else
sync-main:
    python3 scripts/sync_main.py

# what's waiting in every /opt/proj HANDOFF, plus unpushed/uncommitted repos
[positional-arguments]
waiting *args:
    python3 scripts/waiting_sweep.py "$@"

# real ./install.sh in a fresh container, claude shimmed (~10 min; --worktree for uncommitted)
[positional-arguments]
install-gate *args:
    ./scripts/clean-install-gate.sh "$@"

# compare two installer runs in a fresh container (--worktree for uncommitted)
[positional-arguments]
idempotence-gate *args:
    ./scripts/idempotence-gate.sh "$@"

# find and fix drift (CLAUDE.md deploy, hooks, scopes); `just doctor --fix` applies
[positional-arguments]
doctor *args:
    ./scripts/refinery-doctor.sh "$@"

# re-index this repo for jcodemunch and jdocmunch
reindex:
    ./scripts/jcodemunch-reindex.sh && ./scripts/jdocmunch-reindex.sh

# rebuild docs/SKILLS.md and relink global skills into every agent's skill dir
skills:
    .venv/bin/python scripts/gen-skills-reference.py && ./scripts/skill-link.sh link

# skill library on disk, loaded by nothing: just skill-lib sync | list [filter] | add <skill>
[positional-arguments]
skill-lib *args:
    python3 scripts/skill_library.py "$@"

# search cross-project memory: just recall "what did we decide about X"
recall query:
    .venv-memweave/bin/python scripts/memweave/mw_search.py {{quote(query)}} --k 5

# Gemini judges Claude's work: just referee "what it must do" --diff main
[positional-arguments]
referee task *args:
    .venv/bin/python scripts/referee.py --task "$@"

# one headless Antigravity (agy) prompt with honest exit codes
[positional-arguments]
agy *args:
    .venv/bin/python scripts/ask_agy.py "$@"

# one sign-in for agy jobs, once per host: they run in a jail with no keyring (features/antigravity/README.md)
agy-login:
    features/antigravity/agy-jail --login

[positional-arguments]
agy-scratch-clean *args:
    python3 scripts/agy-scratch-clean.py "$@"

# offload report: work sent to agy/Heretic/local vs Claude (default 7 days)
[positional-arguments]
offload *args:
    .venv/bin/python scripts/offload_report.py "$@"

# which local LLM suits this machine: whichllm shortlist, filtered, benched if on disk (--uncensored for abliterated builds)
[positional-arguments]
model-fit *args:
    python3 scripts/model_fit.py "$@"

# workaround detector bench: fire rate on real transcripts (default last 7 days)
[positional-arguments]
workaround-bench *args:
    python3 scripts/workaround_scan.py --replay "$@"

# ask-gate bench: permission questions at turn end on real transcripts, and what William replied (default 30 days)
[positional-arguments]
ask-gate-bench *args:
    python3 scripts/ask_gate.py --replay "$@"

# tool-pick-gate bench: replies that recommend named tools, on real transcripts (default 30 days)
[positional-arguments]
tool-pick-gate-bench *args:
    python3 scripts/tool_pick_gate.py --replay "$@"

# chance-check bench: labelled cases by default; --replay N checks N random real turn ends and prints every flag
[positional-arguments]
chance-bench *args:
    if [ "$#" -eq 0 ]; then set -- --bench; fi; python3 scripts/chance_check.py "$@"

# refusal bench: what Heretic will or won't answer, refusal rate per category, with and without an uncensored system prompt
[positional-arguments]
refusal-bench *args:
    python3 scripts/refusal_bench.py "$@"

# delegate accuracy by kind and level, with resumable results
[positional-arguments]
delegate-bench *args:
    python3 scripts/delegate_bench.py "$@"

# which helper model gets a piece of work, and how to cut its files to fit (runs in your cwd; docs/DELEGATION-CARDS.md)
[positional-arguments]
[no-cd]
delegate-plan *args:
    @python3 "{{justfile_directory()}}/scripts/delegate_plan.py" "$@"

# events this project's tests depend on, and how each gets forced: just forcing-list [--list] [--file F] (runs in your cwd)
[positional-arguments]
forcing-list *args:
    cd "{{invocation_directory()}}" && python3 "{{source_directory()}}/scripts/forcing_list.py" "$@"

# shared RAM gate: just ram-gate status | acquire --gib N --label X [--ttl S] | release ID (exit 1 = refused)
[positional-arguments]
ram-gate *args:
    python3 scripts/ram_gate.py "$@"

# hook bench: replay real transcripts through every behaviour-changing hook — fire rate, errors, false hits
# SessionStart report: just hook-bench --event SessionStart --days 14 --samples-out /tmp/ss-samples.jsonl
[positional-arguments]
hook-bench *args:
    python3 scripts/hook_bench.py "$@"

# hook bench export: bundle transcripts and settings for replay without ~/.claude
hook-bench-export dir="state/hook-bench-export":
    python3 scripts/hook_bench.py --export {{quote(dir)}}

# skill router bench: replay William's real prompts, fire rate and sample hits per routed skill
[positional-arguments]
router-bench *args:
    python3 scripts/router_bench.py "$@"

# RAM bench: Heretic speed before, during and after a scheduled job loads Ollama (start it before a klarheit-rv slot)
[positional-arguments]
ram-bench *args:
    .venv/bin/python scripts/ram_bench.py "$@"

# CI-red alert: read main's latest CI run, Telegram on red (--dry-run prints; --install-cron adds the 15-minute job on this host)
[positional-arguments]
ci-alert *args:
    python3 scripts/ci_red_alert.py "$@"

# Telegram bot chores: just telegram list | check [BOT] | chat-id BOT | send BOT "text" | set-token BOT (docs/RUNBOOKS.md, Telegram bots)
[positional-arguments]
telegram *args:
    python3 scripts/telegram_bots.py "$@"

# self-check bench: how often "check yourself" turns up a real correction (all transcripts)
[positional-arguments]
check-bench *args:
    python3 scripts/check_bench.py "$@"

[positional-arguments]
self-check-yield *args:
    python3 scripts/self_check_yield.py "$@"

# William's meta-questions ("why didn't you…") per session per week, with the Monday trend line
[positional-arguments]
meta-questions *args:
    python3 scripts/meta_questions.py "$@"

# repo scout: build the capability map once (review scout/map.md after)
[positional-arguments]
scout-seed *args:
    python3 scripts/scout/run.py seed "$@"

# repo scout: one nightly run by hand (--dry-run prints instead of sending)
[positional-arguments]
scout *args:
    python3 scripts/scout/run.py run "$@"

# repo scout: map review state, queue, pending message, answers so far
scout-status:
    python3 scripts/scout/run.py status

# repo scout on the agent account: update branch scout-auto, run scout, push it as the scout AGit PR
scout-cycle:
    python3 scripts/scout/publish.py cycle

# offline copies of both venvs + their Pythons: just wheelhouse build|verify|restore <venv> <dest>|cron
[positional-arguments]
wheelhouse *args:
    bash scripts/wheelhouse.sh "$@"

# live build view for any project: just preview publish|watch|status|list (runs in your cwd)
[positional-arguments]
preview *args:
    cd "{{invocation_directory()}}" && "{{source_directory()}}/.venv/bin/python" "{{source_directory()}}/scripts/live_preview/cli.py" "$@"

# chat page for the local model (+ Claude/agy offload) at http://127.0.0.1:8091
[positional-arguments]
chat *args:
    .venv/bin/python scripts/local_chat/server.py "$@"

# Claude Code session with a quiet headless Firefox browser MCP (this session only)
[positional-arguments]
browser *args:
    claude "$@" --mcp-config "$(./scripts/firefox-mcp.sh --config)"

# same as browser, but with a visible Firefox window you can watch and take over
[positional-arguments]
browser-show *args:
    claude "$@" --mcp-config "$(FIREFOX_MCP_SHOW=1 ./scripts/firefox-mcp.sh --config)"

# the buddy's mailbox: just mail check | list | search QUERY | read UID | send --to A --subject S --body T
[positional-arguments]
mail *args:
    .venv/bin/python scripts/buddy_mail.py "$@"

# the buddy's own vault account, read-only: just vault status | list [SEARCH] | get ITEM [--field username|password|totp|uri|notes]
[positional-arguments]
vault *args:
    .venv/bin/python scripts/buddy_vault.py "$@"

# web pages → markdown files for local retrieval: just web2md URL --out DIR [--sitemap|--crawl] [--max N]
[positional-arguments]
web2md *args:
    uv run -q --script scripts/web2md.py "$@"

# start whichever backend config/ask_local.env names (heretic, or Ollama + its model)
ask-local-up:
    ./scripts/ask-local-up.sh

# ask_local's abliterated model (llama-server, 127.0.0.1:8090): just heretic up -d | down | logs (up via dcup)
[positional-arguments]
heretic *args:
    ./scripts/heretic.sh "$@"

# Claude Code on local Heretic, all hooks/skills/MCP intact (when Claude is out of usage): just local-claude [claude args] | check | proxy | stop
[positional-arguments]
local-claude *args:
    cd {{quote(invocation_directory())}} && {{quote(source_directory() / "scripts/local-claude.sh")}} "$@"

# free GPU/RAM/CPU for a game (pick-list, then stop): just game | game restore | game plan | game status
[positional-arguments]
game *args:
    freeplay "$@"

# who gets the GPU: just gpu mtw2 --accept-klarheit-loss (Heretic takes it; Klarheit loses its slots) | shared | status
[positional-arguments]
gpu *args:
    ./scripts/gpu-mode.sh "$@"

# image/video generation (ComfyUI, 127.0.0.1:8188): just comfy up -d | down | logs | build (up via dcup)
[positional-arguments]
comfy *args:
    ./scripts/comfy.sh "$@"

# download + sha256-check ComfyUI's models into /opt/models (optional filter: z-image, wan2.2)
[positional-arguments]
comfy-models *args:
    ./scripts/comfy-models.sh "$@"

# LoRA training (ai-toolkit, CLI): just lora build | check | train <config.yaml> (template: docker/ai-toolkit/flux3-klein-lora.yaml)
[positional-arguments]
lora *args:
    ./scripts/lora.sh "$@"

# one image → /opt/outputs/comfyui: just image "prompt" [--seed N] [--width W --height H] [--ref pic.png ...] (refs → FLUX.2 klein edit; --model z-image --ref → img2img)
# fix one box only: just image "prompt" --ref scene.png --ref face.png --region X,Y,W,H (Qwen; outside pixels kept exactly; writes scene.region-<seed>.png)
# image and video accept --keep-loaded to skip model unload and --keep-heretic as an ignored compatibility flag
[positional-arguments]
image prompt *args:
    python3 scripts/comfy_job.py image "$@"

# one Wan 2.2 clip (832×480, 81 frames) → /opt/outputs/comfyui: just video "prompt" [--frames N] [--ref start.png [--last end.png]] (--ref: starts from that picture, in its shape)
[positional-arguments]
video prompt *args:
    python3 scripts/comfy_job.py video "$@"

# speech-to-text (whisper.cpp, CPU, 127.0.0.1:8092): just whisper up -d | down | logs (up via dcup)
[positional-arguments]
whisper *args:
    ./scripts/speech.sh whisper "$@"

# cloned-voice text-to-speech (Chatterbox Nano, CPU, 127.0.0.1:8093): just tts up -d | down | logs
[positional-arguments]
tts *args:
    ./scripts/speech.sh tts "$@"

# small CPU model for the Pi / tc-vmh-03 (llama-server, 127.0.0.1:8096): SMALL_MODEL=qwen3.5-4b-heretic SMALL_GGUF=… just small up -d
[positional-arguments]
small *args:
    ./scripts/small.sh "$@"

# approve a pull request with one touch of your security key: just approve autark 260 (docs/regent.md)
[group('tools')]
[positional-arguments]
approve *args:
    python3 scripts/regent/approve.py "$@"

# every pull request that waits for you; once you've read them, one touch approves all: just approvals --touch (docs/regent.md)
[group('tools')]
[positional-arguments]
approvals *args:
    python3 scripts/regent/approvals.py "$@"

# ready-made tools across projects: just tools list [TERM] [--tools] | lint [REPO] [--all] | sync [--check] (docs/TOOLS-STANDARD.md)
[group('tools')]
[positional-arguments]
tools *args:
    cd {{quote(invocation_directory())}} && python3 {{quote(source_directory() / "scripts/tools.py")}} "$@"

# jobs agents keep doing by hand, as candidates for new tools (default: last 30 days, 3+ sessions, 2+ steps)
[group('tools')]
[positional-arguments]
tool-mine *args:
    python3 {{quote(source_directory() / "scripts/tool_miner.py")}} "$@"

# notes between projects: just inbox send <project> --topic T | list [PROJECT] | done <file> (runs in your cwd)
[group('tools')]
[positional-arguments]
inbox *args:
    cd {{quote(invocation_directory())}} && python3 {{quote(source_directory() / "scripts/inbox.py")}} "$@"

offline-smoke:
    python3 scripts/offline_smoke.py

# score fixed known-item retrieval probes
[positional-arguments]
recall-bench *args:
    python3 scripts/recall_bench.py run "$@"

# seed known-item probes from the selected corpus
[positional-arguments]
recall-seed *args:
    python3 scripts/recall_bench.py seed "$@"

# open a Gitea PR (--head BRANCH --title T --body-file F); refuses a branch with no commits ahead of base
[positional-arguments]
pr-open *args:
    python3 scripts/gitea_pr.py open "$@"

# hand a branch to agent for an AGit PR (--title T [--body-file F] [--topic T] [--update PR] [--dry-run])
[no-cd]
[positional-arguments]
agit-handoff *args:
    python3 "{{justfile_directory()}}/scripts/agit_handoff.py" "$@"

# update a private repo's origin/main from the local Gitea, read-only: just private-fetch [DIR] [BRANCH]
[no-cd]
[positional-arguments]
private-fetch *args:
    bash "{{justfile_directory()}}/scripts/private_fetch.sh" "$@"

# run a command yourself with its output and exit code kept for the session: just watched-run run ID CMD | wait ID [--last]
[no-cd]
[positional-arguments]
watched-run *args:
    @bash "{{justfile_directory()}}/scripts/watched-run.sh" "$@"

# merge a PR with its head commit pinned; exit 0 only when it really merged
[positional-arguments]
pr-merge pr *args:
    python3 scripts/gitea_pr.py merge "$@"

# wait until each PR is mergeable with green CI, then merge them in order
[positional-arguments]
pr-merge-when-ready +prs:
    python3 scripts/gitea_pr.py merge-when-ready "$@"

# protected PR: wait for William's approval (review or auto-merge) on the head, then green CI, then break-glass
[positional-arguments]
approval-watch repo pr *args:
    python3 scripts/qf_approval_watch.py "$@"

# record this host's Refinery checkout state to state/host-reports/<host>.json
# passes flags through to scripts/host_report.py
[positional-arguments]
host-report *args:
    python3 scripts/host_report.py "$@"

# dry run of the retirement checklist (docs/RETIREMENT.md) for one project; changes nothing
# usage: just retire <project-dir> [--name N] [--no-forge]
[positional-arguments]
retire *args:
    python3 scripts/retire_check.py --check "$@"

# preview merged worktree cleanup (pass --apply to remove)
[positional-arguments]
worktree-cleanup *args:
    python3 scripts/worktree_cleanup.py "$@"

# check repository hygiene for selected paths or a project root
[positional-arguments]
hygiene *args:
    python3 scripts/repo_hygiene.py "$@"
