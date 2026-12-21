#!/usr/bin/env bash
# install-discipline-hooks.sh — link hooks/discipline/*.sh into $CLAUDE_DIR/hooks/discipline and wire each into
# $CLAUDE_DIR/settings.json, then make the PreToolUse guards fail closed.
#
# One code path, two callers (q116):
#   - install-reliability.sh sources it (same shell, so FAIL_CLOSED_RC reaches its final check);
#   - `bash scripts/refinery-doctor.sh --fix --check discipline-hooks` runs it on its own.
# A new discipline hook needs its wiring block here, or a line in config/discipline-hooks-unwired.txt saying why
# not; tests/test_doctor_discipline_hooks.py fails otherwise.

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    set -euo pipefail
    STACK_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    CLAUDE_DIR="${CLAUDE_HOME:-$HOME/.claude}"
    step() { printf '\n==> %s\n'  "$*"; }
    ok()   { printf '    OK  %s\n' "$*"; }
    warn() { printf '    !!  %s\n' "$*" >&2; }
    has()  { command -v "$1" >/dev/null 2>&1; }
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

    # Wire PreToolUse hooks if not already present. Every temp file is made beside settings.json, so each `mv`
    # is a same-filesystem rename: an interrupted run leaves the old or the new file, never a truncated one.
    _settings="$CLAUDE_DIR/settings.json"
    if [ -f "$_settings" ]; then
        # Each of the first three is checked on its own (q116: this block used to skip all three once ANY
        # discipline hook was wired, so a host that lost one of them never got it back).
        _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
        jq '
          def wired(n): [.hooks.PreToolUse[]?.hooks[]?.command // ""] | any(contains(n));
          (if wired("edit-surface-guard") then . else .hooks.PreToolUse += [
            {"matcher":"Edit|Write","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/edit-surface-guard.sh","timeout":10}]}
          ] end)
          | (if wired("grep-guard") then . else .hooks.PreToolUse += [
            {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/grep-guard.sh","timeout":10}]}
          ] end)
          | (if wired("discipline/push-guard") then . else .hooks.PreToolUse += [
            {"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/push-guard.sh","timeout":10}]}
          ] end)
        ' "$_settings" > "$_tmp" \
          && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
          && { cmp -s "$_tmp" <(jq . "$_settings") && { rm -f "$_tmp"; ok "edit-surface/grep/push guards already wired in settings.json"; } \
               || { mv "$_tmp" "$_settings" && ok "edit-surface/grep/push guards wired into settings.json"; }; } \
          || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }

        # Wire credential-guard (all tools) on its own key: the block above skips once any
        # discipline hook exists, so hosts installed before this guard would never get it.
        # `|| exit 1` is load-bearing: a broken guard (bash exits 2 on a syntax error, and
        # 2 means "block") must fail open and loud, never lock every tool out of a session.
        _cred_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("credential-guard"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_cred_already" -eq 0 ]; then
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
        _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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

        # Wire answer-first (every tool) on its own key, same shape as stall-guard: it blocks with
        # exit 2 and fails open itself. After William writes mid-turn, the session answers him
        # before its next tool call (hooks/discipline/answer_first.py).
        _answer_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("answer-first"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_answer_already" -eq 0 ]; then
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
            jq '
              .hooks.PreToolUse += [
                {"matcher":"*","hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/answer-first.sh","timeout":10}]}
              ]
            ' "$_settings" > "$_tmp" \
              && jq -e '.hooks.PreToolUse | length > 0' "$_tmp" >/dev/null \
              && mv "$_tmp" "$_settings" \
              && ok "answer-first PreToolUse hook wired into settings.json" \
              || { warn "jq transform failed — settings.json unchanged"; rm -f "$_tmp"; }
        else
            ok "answer-first PreToolUse hook already wired in settings.json"
        fi

        # Wire ram-gate (Bash) on its own key, same shape as stall-guard: it blocks with exit 2
        # and fails open itself. 15 s: it may ask `virsh dominfo` (5 s cap) for a domain's size.
        _ramgate_already=$(jq '[.hooks.PreToolUse[]?.hooks[]?.command // ""] | map(select(contains("ram-gate"))) | length' "$_settings" 2>/dev/null || echo 0)
        if [ "$_ramgate_already" -eq 0 ]; then
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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
            _tmp=$(mktemp "$(dirname "$_settings")/.settings.json.XXXXXX")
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


if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    exit "$FAIL_CLOSED_RC"
fi
