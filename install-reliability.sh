#!/usr/bin/env bash
# install-reliability.sh — installs the reliability layer on Linux/macOS.
#
# Copies our four custom skills (prior-art-check, judge, outcomes,
# orchestrator) into ~/.claude/skills/ as they become available, and
# clones dwarvesf/claude-guardrails ready for
# install-guardrails.sh to consume.
#
# Superpowers and Ralph are installed separately from within Claude Code
# via /plugin install — see README.md step 6.
#
# Config drift: bash scripts/refinery-doctor.sh [--fix]

set -euo pipefail
STACK_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$STACK_ROOT"

CLAUDE_DIR="${CLAUDE_HOME:-$HOME/.claude}"

step() { printf '\n==> %s\n'  "$*"; }
ok()   { printf '    OK  %s\n' "$*"; }
warn() { printf '    !!  %s\n' "$*" >&2; }
has()  { command -v "$1" >/dev/null 2>&1; }

# ── Custom skills ────────────────────────────────────────────────────────
step "Installing custom skills to $CLAUDE_DIR/skills"
mkdir -p "$CLAUDE_DIR/skills"
if [ ! -d "$STACK_ROOT/global-skills" ]; then
    warn "global-skills/ directory not found — no skills will be installed"
fi
for src in "$STACK_ROOT/global-skills"/*/; do
    [ -d "$src" ] || continue
    skill_name=$(basename "$src")
    dst="$CLAUDE_DIR/skills/$skill_name"
    if [ -L "$dst" ] && [ "$(readlink -f "$dst")" = "$(readlink -f "$src")" ]; then
        ok "skill already linked: $skill_name"
        continue
    fi
    rm -rf "$dst"
    ln -sfn "$src" "$dst"
    ok "skill installed: $skill_name"
done

# ── Prune stale skill symlinks (targets removed from global-skills) ───────────
for link in "$CLAUDE_DIR/skills"/*; do
    [ -L "$link" ] || continue   # only symlinks; leave real dirs alone
    [ -e "$link" ] && continue   # target still exists — keep
    rm -f "$link"
    ok "removed stale skill symlink: $(basename "$link")"
done

# ── Cross-harness skills ─────────────────────────────────────────────────────
# ~/.agents/skills (Codex, Copilot CLI, Gemini CLI) and ~/.gemini/skills (Antigravity).
# skill-link.sh never replaces a real directory there; it only manages its own links.
step "Linking global skills into ~/.agents/skills and ~/.gemini/skills"
bash "$STACK_ROOT/scripts/skill-link.sh" link
for dest in "$HOME/.agents/skills" "$HOME/.gemini/skills"; do
    missing_agents=0
    for src in "$STACK_ROOT/global-skills"/*/; do
        [ -d "$src" ] || continue
        [ -e "$dest/$(basename "$src")" ] || missing_agents=$((missing_agents + 1))
    done
    if [ "$missing_agents" -eq 0 ]; then
        ok "global skills linked into $dest"
    else
        warn "$missing_agents global skill(s) not linked into $dest (a real dir or foreign link has the name, or linking failed)"
    fi
done

# ── Agents ───────────────────────────────────────────────────────────────────
step "Installing agents to $CLAUDE_DIR/agents"
mkdir -p "$CLAUDE_DIR/agents"
if [ ! -d "$STACK_ROOT/global-agents" ]; then
    warn "global-agents/ directory not found — no agents will be installed"
else
    for src in "$STACK_ROOT/global-agents"/*.md; do
        [ -f "$src" ] || continue
        agent_name=$(basename "$src")
        dst="$CLAUDE_DIR/agents/$agent_name"
        if [ -L "$dst" ] && [ "$(readlink -f "$dst")" = "$(readlink -f "$src")" ]; then
            ok "agent already linked: $agent_name"
            continue
        fi
        rm -f "$dst"
        ln -sfn "$src" "$dst"
        ok "agent installed: $agent_name"
    done
    # Prune links to agents dropped from global-agents/ (five were, 2026-10-23).
    # Only dangling symlinks that point into global-agents/ are touched; a user's
    # own agent files and links elsewhere are left alone.
    for dst in "$CLAUDE_DIR/agents"/*.md; do
        [ -L "$dst" ] && [ ! -e "$dst" ] || continue
        case "$(readlink "$dst")" in
            "$STACK_ROOT/global-agents/"*) rm -f "$dst"; ok "agent removed (dropped upstream): $(basename "$dst")" ;;
        esac
    done
fi

# ── Workflows ────────────────────────────────────────────────────────────────
step "Installing workflows to $CLAUDE_DIR/workflows"
mkdir -p "$CLAUDE_DIR/workflows"
for src in "$STACK_ROOT/global-workflows"/*.js; do
    [ -f "$src" ] || continue
    wf_name=$(basename "$src")
    dst="$CLAUDE_DIR/workflows/$wf_name"
    if [ -L "$dst" ] && [ "$(readlink -f "$dst")" = "$(readlink -f "$src")" ]; then
        ok "workflow already linked: $wf_name"
        continue
    fi
    # Replace only a plain file identical to the repo copy; anything else (a different file,
    # a link elsewhere, a directory) is someone's local work and is left alone.
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        if [ -L "$dst" ] || ! [ -f "$dst" ] || ! cmp -s "$dst" "$src"; then
            warn "workflow $wf_name exists and is not the repo copy — left alone; reconcile by hand"
            continue
        fi
    fi
    rm -f "$dst"
    ln -sfn "$src" "$dst"
    ok "workflow installed: $wf_name"
done

# ── Write OUTCOMES_MAX_ITERATIONS to settings.json ───────────────────────────
step "Ensuring OUTCOMES_MAX_ITERATIONS in $CLAUDE_DIR/settings.json"
python3 - "$CLAUDE_DIR/settings.json" << 'PYPATCH'
import sys, json, pathlib
p = pathlib.Path(sys.argv[1])
d = json.loads(p.read_text()) if p.exists() else {}
env = d.setdefault("env", {})
if "OUTCOMES_MAX_ITERATIONS" not in env:
    env["OUTCOMES_MAX_ITERATIONS"] = "5"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=2))
    print("  OK  OUTCOMES_MAX_ITERATIONS=5 written to settings.json")
else:
    print(f"  OK  OUTCOMES_MAX_ITERATIONS already set ({env['OUTCOMES_MAX_ITERATIONS']})")
PYPATCH

# ── Pre-mortem guard hooks (surface-write-guard) ─────────────────────────
# Separate from discipline/ on purpose: these are registered in settings.json
# under ~/.claude/hooks/pre-mortem-guard/, so the symlink must land on that
# exact path. Linking them into discipline/ instead would create a second,
# unregistered copy while the live one kept running unchanged.
#
# surface-write-guard.sh was a real file here for months — outside install.sh
# and refinery-doctor --fix, so it was lost on a machine rebuild and no PR
# could reach its defects. This section is what makes it versioned.
#
# Existing real files are replaced by symlinks. Content is preserved in git, so
# nothing is lost; verify afterwards with:
#   ls -l ~/.claude/hooks/pre-mortem-guard/
step "Installing pre-mortem guard hooks to $CLAUDE_DIR/hooks/pre-mortem-guard"
mkdir -p "$CLAUDE_DIR/hooks/pre-mortem-guard"
if [ ! -d "$STACK_ROOT/hooks/pre-mortem-guard" ]; then
    warn "hooks/pre-mortem-guard/ not found in repo — skipping"
else
    for hook_src in "$STACK_ROOT/hooks/pre-mortem-guard/"*.sh; do
        [ -f "$hook_src" ] || continue
        hook_name=$(basename "$hook_src")
        dst="$CLAUDE_DIR/hooks/pre-mortem-guard/$hook_name"
        rm -f "$dst"
        ln -sfn "$(readlink -f "$hook_src")" "$dst"
        chmod +x "$hook_src"
        ok "pre-mortem guard linked: $hook_name"
    done
fi

# ── Discipline hooks (edit-surface-guard, grep-guard, push-guard, offload-check, self-work-budget) ──
step "Installing discipline hooks to $CLAUDE_DIR/hooks/discipline"
mkdir -p "$CLAUDE_DIR/hooks/discipline"
if [ ! -d "$STACK_ROOT/hooks/discipline" ]; then
    warn "hooks/discipline/ not found in repo — skipping discipline hook install"
else
    for hook_src in "$STACK_ROOT/hooks/discipline/"*.sh; do
        [ -f "$hook_src" ] || continue
        hook_name=$(basename "$hook_src")
        dst="$CLAUDE_DIR/hooks/discipline/$hook_name"
        rm -f "$dst"
        ln -sfn "$(readlink -f "$hook_src")" "$dst"
        chmod +x "$hook_src"
        ok "discipline hook linked: $hook_name"
    done

    # Wire PreToolUse hooks if not already present
    _settings="$CLAUDE_DIR/settings.json"
    if [ -f "$_settings" ]; then
        _already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("discipline"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Edit|Write","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/edit-surface-guard.sh","timeout":10}]},
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/grep-guard.sh","timeout":10}]},
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/push-guard.sh","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "discipline PreToolUse hooks wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "discipline PreToolUse hooks already wired in settings.json"
        fi

        # Wire credential-guard (all tools) on its own key: the block above skips once any
        # discipline hook exists, so hosts installed before this guard would never get it.
        # `|| exit 1` is load-bearing: a broken guard (bash exits 2 on a syntax error, and
        # 2 means "block") must fail open and loud, never lock every tool out of a session.
        _cred_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("credential-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_cred_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"*","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/credential-guard.sh || exit 1","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "credential-guard PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "credential-guard PreToolUse hook already wired in settings.json"
        fi

        # Wire delegate-trouble on its own keys: PostToolUse on the delegate tools (a failed call
        # is logged and the session told to report it) and UserPromptSubmit (--recovered: tell a
        # session once when a backend that failed it works again). `|| exit 0`: it never blocks.
        # Each event is checked on its own, so a half-wired host gets the missing half, not a duplicate.
        _tmp=$(mktemp)
        jq '
          def has_dt(ev): [.hooks[ev][]?.hooks[]?.command // ""] | any(contains("delegate-trouble"));
          (if has_dt("PostToolUse") then . else .hooks.PostToolUse += [
            {"matcher":"mcp__delegate__.*|mcp__ask_local__.*","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/delegate-trouble.sh || exit 0","timeout":10}]}
          ] end)
          | (if has_dt("UserPromptSubmit") then . else .hooks.UserPromptSubmit += [
            {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/delegate-trouble.sh --recovered || exit 0","timeout":5}]}
          ] end)
        ' "$_settings" > "$_tmp" \
          && jq -e '.hooks.PostToolUse | length > 0' "$_tmp" >/dev/null \
          && { cmp -s "$_tmp" <(jq . "$_settings") && { rm -f "$_tmp"; ok "delegate-trouble hooks already wired in settings.json"; } \
               || { mv "$_tmp" "$_settings" && ok "delegate-trouble hooks wired into settings.json"; }; } \
          || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }

        # Wire offload-check (Agent tool) on its own key, for the same reason as credential-guard.
        # `|| exit 1` keeps a broken script (bash exit 2 = block) from denying every subagent.
        _offload_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("offload-check"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_offload_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Agent","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/offload-check.sh || exit 1","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "offload-check PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "offload-check PreToolUse hook already wired in settings.json"
        fi

        # Wire stall-guard (Bash) on its own key, for the same reason as credential-guard.
        # It blocks with exit 2, so no `|| exit 1` here (that would turn every block into a pass);
        # the wrapper fails open itself: anything but a clean exit 2 from the judge passes.
        _stall_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("stall-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_stall_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/stall-guard.sh","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "stall-guard PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "stall-guard PreToolUse hook already wired in settings.json"
        fi

        # Wire ram-gate (Bash) on its own key, same shape as stall-guard: it blocks with exit 2
        # and fails open itself. 15 s: it may ask `virsh dominfo` (5 s cap) for a domain's size.
        _ramgate_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("ram-gate"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_ramgate_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/ram-gate.sh","timeout":15}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "ram-gate PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "ram-gate PreToolUse hook already wired in settings.json"
        fi

        # Wire delete-guard (Bash): blocks deletes outside the repo and temp dirs (rm of ~ paths,
        # virsh --remove-all-storage, git reset --hard, docker volume rm, just recipes running
        # those). Exit 2 blocks, so no `|| exit 1`; the wrapper falls back to a regex rather
        # than failing open. 15 s: it may run `just --show` (5 s cap). Added 2026-11-27 after
        # `just vm-destroy` deleted the RHEL ISO attached to a lab VM.
        _delguard_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("delete-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_delguard_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/delete-guard.sh","timeout":15}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "delete-guard PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "delete-guard PreToolUse hook already wired in settings.json"
        fi

        # Wire publish-guard (Bash + publishing MCP tools): agents can't publish or upload
        # anatomy-lab invention material (publish.mjs, claude.ai artifacts/Docs, Drive, Gmail,
        # scp/rsync/rclone to a remote, curl/wget/gh uploads). No override: William publishes by
        # hand. Exit 2 blocks; the wrapper falls back to a regex rather than failing open.
        # Added 2026-12-05 (QF Stage 3).
        _pubguard_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("publish-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_pubguard_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Bash|mcp__claude-artifacts__.*|mcp__claude_ai_.*","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/publish-guard.sh","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "publish-guard PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "publish-guard PreToolUse hook already wired in settings.json"
        fi

        # Wire self-work-budget on its own key, for the same reason as credential-guard.
        # `|| exit 1` keeps a broken script (bash exit 2 = block) from denying every tool.
        _budget_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("self-work-budget"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_budget_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Read|Edit|Write|MultiEdit|NotebookEdit|Bash|Grep|Glob|mcp__delegate__.*|mcp__ask_local__.*","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/self-work-budget.sh || exit 1","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "self-work-budget PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "self-work-budget PreToolUse hook already wired in settings.json"
        fi

        # Wire verify-before-delegate: the first delegation per session waits for verifiable-task.
        _vbd_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("verify-before-delegate"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_vbd_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Agent|Task|mcp__delegate__ask_.*|mcp__ask_local__(ask|summarize|extract)_local","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/verify-before-delegate.sh || exit 1","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "verify-before-delegate PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "verify-before-delegate PreToolUse hook already wired in settings.json"
        fi

        # Wire preflight-gate (Bash) on its own key, for the same reason as credential-guard.
        # Runs a trusted repo's .claude/preflight.toml checks (scripts/preflight_gate.py).
        # Timeout 120 s: the script caps each check at 100 s so a kill never lands first.
        # `|| exit 1` keeps a broken script (bash exit 2 = block) from denying every command.
        _pf_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("preflight-gate"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_pf_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/preflight-gate.sh || exit 1","timeout":120}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "preflight-gate PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "preflight-gate PreToolUse hook already wired in settings.json"
        fi

        # Wire session-edit-guard (edit tools) on its own key, for the same reason as credential-guard.
        # Refuses edits into a checkout another live Claude session works in (scripts/session_edit_guard.py).
        # `|| exit 1` keeps a broken script (bash exit 2 = block) from denying every edit.
        _seg_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("session-edit-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_seg_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.PreToolUse += [
                {"matcher":"Edit|Write|MultiEdit|NotebookEdit","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/session-edit-guard.sh || exit 1","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "session-edit-guard PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "session-edit-guard PreToolUse hook already wired in settings.json"
        fi

        # Wire Stop hook (unpushed-warn) if not already present
        _stop_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("unpushed"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_stop_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/unpushed-warn.sh","timeout":8}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "unpushed-warn Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "unpushed-warn Stop hook already wired in settings.json"
        fi

        # Wire workaround-scan Stop hook on its own key, for the same reason as credential-guard.
        # It blocks a stop once per turn; `|| exit 0` makes a broken script never block one.
        _scan_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("workaround-scan"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_scan_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/workaround-scan.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "workaround-scan Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "workaround-scan Stop hook already wired in settings.json"
        fi

        # Wire sudo-handoff-check Stop hook on its own key, for the same reason as credential-guard.
        # It blocks a stop once per turn; `|| exit 0` makes a broken script never block one.
        _sudo_handoff_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("sudo-handoff-check.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_sudo_handoff_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/sudo-handoff-check.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "sudo-handoff-check Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "sudo-handoff-check Stop hook already wired in settings.json"
        fi

        # Wire handoff-watch-check Stop hook on its own key: a run file that logs to
        # william-run.log must not be handed over with no watch armed. Same once-per-turn,
        # fail-open shape as sudo-handoff-check.
        _hwatch_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("handoff-watch-check.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_hwatch_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/handoff-watch-check.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "handoff-watch-check Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "handoff-watch-check Stop hook already wired in settings.json"
        fi

        # Wire ui-steps-scan Stop hook: vendor GUI steps must be looked up this turn and come
        # with the CLI way (scripts/ui_steps_scan.py). Same once-per-turn, fail-open shape.
        _ui_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("ui-steps-scan.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_ui_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/ui-steps-scan.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "ui-steps-scan Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "ui-steps-scan Stop hook already wired in settings.json"
        fi

        # Wire self-check Stop hook: forces one evidence-backed check pass on long replies
        # (scripts/self_check.py). Same once-per-turn, fail-open shape as workaround-scan.
        _sc_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("self-check.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_sc_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/self-check.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "self-check Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "self-check Stop hook already wired in settings.json"
        fi

        # Wire ask-gate Stop hook: a turn ending on a permission question for reversible, agreed
        # work gets one forced retry (scripts/ask_gate.py). Same shape as self-check.
        _ag_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("ask-gate.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_ag_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/ask-gate.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "ask-gate Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "ask-gate Stop hook already wired in settings.json"
        fi

        # Wire tool-pick-gate Stop hook: a reply recommending tools that no recent alternatives
        # scan covers gets one forced retry (scripts/tool_pick_gate.py). Same shape as ask-gate.
        _tp_already=$(jq '[.hooks.Stop[]?.hooks[]?.command // ""] | map(select(contains("tool-pick-gate.sh"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_tp_already" -eq 0 ]; then
            _tmp=$(mktemp)
            jq '
              .hooks.Stop += [
                {"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/tool-pick-gate.sh || exit 0","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.Stop | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "tool-pick-gate Stop hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "tool-pick-gate Stop hook already wired in settings.json"
        fi
    else
        warn "settings.json not found — run install-guardrails.sh first, then re-run this script"
    fi
fi

# Bounded and checked (2026-12-07: a regex hang here ran for 17 minutes and the installer still said "complete").
FAIL_CLOSED_RC=0
timeout 60 python3 "$STACK_ROOT/scripts/hooks_fail_closed.py" --apply --settings "$CLAUDE_DIR/settings.json" || FAIL_CLOSED_RC=$?
if [ "$FAIL_CLOSED_RC" -eq 0 ]; then
    ok "PreToolUse guards configured to fail closed"
else
    warn "FAILED: hooks_fail_closed.py --apply exited $FAIL_CLOSED_RC (124 = timed out after 60 s)."
    warn "The guards are NOT fail-closed. Check: python3 $STACK_ROOT/scripts/hooks_fail_closed.py --check"
fi

# ── jdocmunch-watch summaries-off drop-in ────────────────────────────────
# Lives outside the repo in ~/.config/systemd/user/jdocmunch-watch.service.d/, so a
# machine rebuild lost it with nothing to restore it (healthcheck only reported it).
# Not applicable until the watcher unit exists; never replaces an existing drop-in
# that already sets the flag. refinery-doctor --fix restores it the same way.
step "Ensuring jdocmunch-watch runs with --no-ai-summaries"
_dropin_state=$(bash "$STACK_ROOT/scripts/jdocmunch-watch-dropin.sh" install | tail -n 1) || _dropin_state="error"
case "$_dropin_state" in
    no-unit)   ok "jdocmunch-watch unit not installed — nothing to do" ;;
    present)   ok "jdocmunch-watch drop-in already present" ;;
    installed) ok "jdocmunch-watch drop-in written, systemd reloaded" ;;
    *)         warn "jdocmunch-watch drop-in install failed ($_dropin_state) — run: bash scripts/jdocmunch-watch-dropin.sh install" ;;
esac

# ── Clone dwarvesf/claude-guardrails ─────────────────────────────────────
step "Installing dwarvesf/claude-guardrails"
if [ -d "$STACK_ROOT/claude-guardrails" ]; then
    ok "claude-guardrails already cloned; pulling latest"
    (cd "$STACK_ROOT/claude-guardrails" && git pull --ff-only) || warn "pull failed (non-fatal)"
else
    if ! has git; then
        warn "git not found; cannot clone claude-guardrails. Run ./prerequisites.sh first."
        exit 1
    fi
    git clone --depth 1 https://github.com/dwarvesf/claude-guardrails.git "$STACK_ROOT/claude-guardrails"
    ok "claude-guardrails cloned"
fi

# ── Claude plugins (superpowers, ralph-loop) ───────────────────────────────
step "Installing Claude plugins (superpowers, ralph-loop)"
if ! has claude; then
    warn "claude CLI not found — plugins NOT installed. After installing Claude Code, run:"
    warn "  claude plugin marketplace add anthropics/claude-code"
    warn "  claude plugin install superpowers@claude-plugins-official --scope user"
    warn "  claude plugin install ralph-loop@claude-code-plugins --scope user"
else
    _mkts_json="${CLAUDE_DIR}/plugins/known_marketplaces.json"
    _plugins_json="${CLAUDE_DIR}/plugins/installed_plugins.json"

    # Register claude-code-plugins marketplace (for ralph-loop)
    if [ ! -f "$_mkts_json" ] || ! jq -e '.["claude-code-plugins"]' "$_mkts_json" >/dev/null 2>&1; then
        claude plugin marketplace add anthropics/claude-code >/dev/null 2>&1 \
            && ok "marketplace registered: claude-code-plugins" \
            || warn "FAIL: could not register claude-code-plugins marketplace"
    else
        ok "marketplace already registered: claude-code-plugins"
    fi

    # Register claude-plugins-official marketplace (for superpowers)
    if [ ! -f "$_mkts_json" ] || ! jq -e '.["claude-plugins-official"]' "$_mkts_json" >/dev/null 2>&1; then
        claude plugin marketplace add anthropics/claude-plugins-official >/dev/null 2>&1 \
            && ok "marketplace registered: claude-plugins-official" \
            || warn "FAIL: could not register claude-plugins-official marketplace"
    else
        ok "marketplace already registered: claude-plugins-official"
    fi

    # Install superpowers at user scope if not already
    _sp_user=0
    [ -f "$_plugins_json" ] && _sp_user=$(jq -r '(.plugins["superpowers@claude-plugins-official"] // []) | map(select(.scope == "user")) | length' "$_plugins_json" 2>/dev/null || echo 0)
    if [ "$_sp_user" -eq 0 ]; then
        claude plugin install superpowers@claude-plugins-official --scope user >/dev/null 2>&1 || true
        _sp_verify=$(jq -r '(.plugins["superpowers@claude-plugins-official"] // []) | map(select(.scope == "user")) | length' "$_plugins_json" 2>/dev/null || echo 0)
        [ "$_sp_verify" -gt 0 ] && ok "plugin installed (user scope): superpowers" || warn "FAIL: superpowers install did not register — run /plugin install superpowers@claude-plugins-official manually"
    else
        ok "plugin already installed (user scope): superpowers"
    fi

    # Install ralph-loop at user scope if not already
    _rw_user=0
    [ -f "$_plugins_json" ] && _rw_user=$(jq -r '(.plugins["ralph-loop@claude-code-plugins"] // []) | map(select(.scope == "user")) | length' "$_plugins_json" 2>/dev/null || echo 0)
    if [ "$_rw_user" -eq 0 ]; then
        # `|| true`: under set -e a failed install (e.g. a renamed plugin) aborted the whole
        # installer before the warn below could say why; ralph-wiggum → ralph-loop did, 2026-10-31
        claude plugin install ralph-loop@claude-code-plugins --scope user >/dev/null 2>&1 || true
        _rw_verify=$(jq -r '(.plugins["ralph-loop@claude-code-plugins"] // []) | map(select(.scope == "user")) | length' "$_plugins_json" 2>/dev/null || echo 0)
        [ "$_rw_verify" -gt 0 ] && ok "plugin installed (user scope): ralph-loop" || warn "FAIL: ralph-loop install did not register — run /plugin install ralph-loop@claude-code-plugins manually"
    else
        ok "plugin already installed (user scope): ralph-loop"
    fi
fi

step "Reliability layer: skills, agents, guardrails, and plugins installed"
cat <<EOF

Next:
  1. Install guardrails (PreToolUse, UserPromptSubmit, PostToolUse hooks):
       ./install-guardrails.sh

  2. (Optional) Langfuse observability:
       ./install-langfuse.sh

Documentation:
  docs/RELIABILITY.md — how each piece fits together and when to turn it off.
EOF
if [ "$FAIL_CLOSED_RC" -ne 0 ]; then
    warn "install-reliability: INCOMPLETE: the fail-closed step failed (rc $FAIL_CLOSED_RC); see above."
    exit 1
fi
