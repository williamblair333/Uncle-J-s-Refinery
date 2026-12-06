# Uncle J's Refinery — run `just` for this list.
# Each recipe is one line; the logic lives in the scripts it calls.

# list recipes
default:
    @just --list

# install or repair the stack (idempotent)
setup *args:
    ./install.sh {{args}}

# run the tests (only tests/: bare pytest also collects third-party clones in reviewed/)
test *args:
    .venv/bin/python -m pytest -q tests {{args}}

# check documented repository paths and recipes
doc-claims:
    python3 scripts/doc_claims.py --baseline bench/doc-claims-baseline.txt

# credential scan of every tracked file: prints path:line and pattern name, never the value (read-only)
leak-scan:
    python3 scripts/tracked_leak_scan.py

# invisible-Unicode sweep of tracked files + vendored-engine drift check (read-only)
audit:
    ./scripts/jscrub/audit-repo.sh

# rotate state logs and expire old files (use --check to preview)
rotate-state *args:
    python3 scripts/rotate_state.py {{args}}

# stack health: servers, indexes, crons, skills (quick; --full adds a ~30 s smoke test)
health *args:
    ./healthcheck.sh {{args}}

lock-drift:
    python3 scripts/lock_drift.py

# bring the main checkout to origin/main; drops only a uv.lock identical to origin/main's, stops on anything else
sync-main:
    python3 scripts/sync_main.py

# what's waiting in every /opt/proj HANDOFF, plus unpushed/uncommitted repos
waiting *args:
    python3 scripts/waiting_sweep.py {{args}}

# real ./install.sh in a fresh container, claude shimmed (~10 min; --worktree for uncommitted)
install-gate *args:
    ./scripts/clean-install-gate.sh {{args}}

# compare two installer runs in a fresh container (--worktree for uncommitted)
idempotence-gate *args:
    ./scripts/idempotence-gate.sh {{args}}

# find and fix drift (CLAUDE.md deploy, hooks, scopes); `just doctor --fix` applies
doctor *args:
    ./scripts/refinery-doctor.sh {{args}}

# re-index this repo for jcodemunch and jdocmunch
reindex:
    ./scripts/jcodemunch-reindex.sh && ./scripts/jdocmunch-reindex.sh

# rebuild docs/SKILLS.md and relink global skills into every agent's skill dir
skills:
    .venv/bin/python scripts/gen-skills-reference.py && ./scripts/skill-link.sh link

# skill library on disk, loaded by nothing: just skill-lib sync | list [filter] | add <skill>
skill-lib *args:
    python3 scripts/skill_library.py {{args}}

# search cross-project memory: just recall "what did we decide about X"
recall query:
    .venv-memweave/bin/python scripts/memweave/mw_search.py "{{query}}" --k 5

# Gemini judges Claude's work: just referee "what it must do" --diff main
referee task *args:
    .venv/bin/python scripts/referee.py --task "{{task}}" {{args}}

# one headless Antigravity (agy) prompt with honest exit codes
agy *args:
    .venv/bin/python scripts/ask_agy.py {{args}}

# one sign-in for agy jobs, once per host: they run in a jail with no keyring (features/antigravity/README.md)
agy-login:
    features/antigravity/agy-jail --login

agy-scratch-clean *args:
    python3 scripts/agy-scratch-clean.py {{args}}

# offload report: work sent to agy/Heretic/local vs Claude (default 7 days)
offload *args:
    .venv/bin/python scripts/offload_report.py {{args}}

# workaround detector bench: fire rate on real transcripts (default last 7 days)
workaround-bench *args:
    python3 scripts/workaround_scan.py --replay {{args}}

# ask-gate bench: permission questions at turn end on real transcripts, and what William replied (default 30 days)
ask-gate-bench *args:
    python3 scripts/ask_gate.py --replay {{args}}

# tool-pick-gate bench: replies that recommend named tools, on real transcripts (default 30 days)
tool-pick-gate-bench *args:
    python3 scripts/tool_pick_gate.py --replay {{args}}

# chance-check bench: labelled cases by default; --replay N checks N random real turn ends and prints every flag
chance-bench *args:
    python3 scripts/chance_check.py {{ if args == "" { "--bench" } else { args } }}

# refusal bench: what Heretic will or won't answer, refusal rate per category, with and without an uncensored system prompt
refusal-bench *args:
    python3 scripts/refusal_bench.py {{args}}

# events this project's tests depend on, and how each gets forced: just forcing-list [--list] [--file F] (runs in your cwd)
forcing-list *args:
    cd "{{invocation_directory()}}" && python3 "{{source_directory()}}/scripts/forcing_list.py" {{args}}

# shared RAM gate: just ram-gate status | acquire --gib N --label X [--ttl S] | release ID (exit 1 = refused)
ram-gate *args:
    python3 scripts/ram_gate.py {{args}}

# hook bench: replay real transcripts through every behaviour-changing hook — fire rate, errors, false hits
# SessionStart report: just hook-bench --event SessionStart --days 14 --samples-out /tmp/ss-samples.jsonl
hook-bench *args:
    python3 scripts/hook_bench.py {{args}}

# hook bench export: bundle transcripts and settings for replay without ~/.claude
hook-bench-export dir="state/hook-bench-export":
    python3 scripts/hook_bench.py --export {{dir}}

# skill router bench: replay William's real prompts, fire rate and sample hits per routed skill
router-bench *args:
    python3 scripts/router_bench.py {{args}}

# RAM bench: Heretic speed before, during and after a scheduled job loads Ollama (start it before a klarheit-rv slot)
ram-bench *args:
    .venv/bin/python scripts/ram_bench.py {{args}}

# CI-red alert: read main's latest CI run, Telegram on red (--dry-run prints; --install-cron adds the 15-minute job on this host)
ci-alert *args:
    python3 scripts/ci_red_alert.py {{args}}

# self-check bench: how often "check yourself" turns up a real correction (all transcripts)
check-bench *args:
    python3 scripts/check_bench.py {{args}}

self-check-yield *args:
    python3 scripts/self_check_yield.py {{args}}

# William's meta-questions ("why didn't you…") per session per week, with the Monday trend line
meta-questions *args:
    python3 scripts/meta_questions.py {{args}}

# repo scout: build the capability map once (review scout/map.md after)
scout-seed *args:
    python3 scripts/scout/run.py seed {{args}}

# repo scout: one nightly run by hand (--dry-run prints instead of sending)
scout *args:
    python3 scripts/scout/run.py run {{args}}

# repo scout: map review state, queue, pending message, answers so far
scout-status:
    python3 scripts/scout/run.py status

# offline copies of both venvs + their Pythons: just wheelhouse build|verify|restore <venv> <dest>|cron
wheelhouse *args:
    bash scripts/wheelhouse.sh {{args}}

# live build view for any project: just preview publish|watch|status|list (runs in your cwd)
[positional-arguments]
preview *args:
    cd "{{invocation_directory()}}" && "{{source_directory()}}/.venv/bin/python" "{{source_directory()}}/scripts/live_preview/cli.py" "$@"

# chat page for the local model (+ Claude/agy offload) at http://127.0.0.1:8091
chat *args:
    .venv/bin/python scripts/local_chat/server.py {{args}}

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
heretic *args:
    ./scripts/heretic.sh {{args}}

# Claude Code on local Heretic, all hooks/skills/MCP intact (when Claude is out of usage): just local-claude [claude args] | check | proxy | stop
[positional-arguments]
local-claude *args:
    cd {{quote(invocation_directory())}} && {{quote(source_directory() / "scripts/local-claude.sh")}} "$@"

# free GPU/RAM/CPU for a game (pick-list, then stop): just game | game restore | game plan | game status
game *args:
    freeplay {{args}}

# who gets the GPU: just gpu mtw2 --accept-klarheit-loss (Heretic takes it; Klarheit loses its slots) | shared | status
gpu *args:
    ./scripts/gpu-mode.sh {{args}}

# image/video generation (ComfyUI, 127.0.0.1:8188): just comfy up -d | down | logs | build (up via dcup)
comfy *args:
    ./scripts/comfy.sh {{args}}

# download + sha256-check ComfyUI's models into /opt/models (optional filter: z-image, wan2.2)
comfy-models *args:
    ./scripts/comfy-models.sh {{args}}

# LoRA training (ai-toolkit, CLI): just lora build | check | train <config.yaml> (template: docker/ai-toolkit/flux3-klein-lora.yaml)
lora *args:
    ./scripts/lora.sh {{args}}

# one image → /opt/outputs/comfyui: just image "prompt" [--seed N] [--width W --height H] [--ref pic.png ...] (refs → FLUX.2 klein edit; --model z-image --ref → img2img)
# fix one box only: just image "prompt" --ref scene.png --ref face.png --region X,Y,W,H (Qwen; outside pixels kept exactly; writes scene.region-<seed>.png)
# image and video accept --keep-loaded to skip model unload and --keep-heretic as an ignored compatibility flag
image prompt *args:
    python3 scripts/comfy_job.py image "{{prompt}}" {{args}}

# one Wan 2.2 clip (832×480, 81 frames) → /opt/outputs/comfyui: just video "prompt" [--frames N]
video prompt *args:
    python3 scripts/comfy_job.py video "{{prompt}}" {{args}}

# speech-to-text (whisper.cpp, CPU, 127.0.0.1:8092): just whisper up -d | down | logs (up via dcup)
whisper *args:
    ./scripts/speech.sh whisper {{args}}

# cloned-voice text-to-speech (Chatterbox Nano, CPU, 127.0.0.1:8093): just tts up -d | down | logs
tts *args:
    ./scripts/speech.sh tts {{args}}

# small CPU model for the Pi / tc-vmh-03 (llama-server, 127.0.0.1:8096): SMALL_MODEL=qwen3.5-4b-heretic SMALL_GGUF=… just small up -d
small *args:
    ./scripts/small.sh {{args}}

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
recall-bench *args:
    python3 scripts/recall_bench.py run {{args}}

# seed known-item probes from the selected corpus
recall-seed *args:
    python3 scripts/recall_bench.py seed {{args}}

# open a Gitea PR (--head BRANCH --title T --body-file F); refuses a branch with no commits ahead of base
pr-open *args:
    python3 scripts/gitea_pr.py open {{args}}

# merge a PR with its head commit pinned; exit 0 only when it really merged
pr-merge pr *args:
    python3 scripts/gitea_pr.py merge {{pr}} {{args}}

# wait until each PR is mergeable with green CI, then merge them in order
pr-merge-when-ready +prs:
    python3 scripts/gitea_pr.py merge-when-ready {{prs}}

# record this host's Refinery checkout state to state/host-reports/<host>.json
host-report *args:
    python3 scripts/host_report.py {{args}}
