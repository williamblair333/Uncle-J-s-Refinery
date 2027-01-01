#!/usr/bin/env bash
# refinery-doctor.sh — config schema drift detection and repair.
#
# Checks for .env key renames, stack MCP servers shadowed by a
# local/project scope, a missing jcodemunch compaction-restore hook, the
# jdocmunch-watch summaries-off drop-in, CLAUDE.md drift, the dcup port-registry guard,
# placeholder values, and the Alt+V image-paste keybinding. Distinct from healthcheck.sh
# (runtime health).
#
# Usage:
#   bash scripts/refinery-doctor.sh            # dry-run: report only
#   bash scripts/refinery-doctor.sh --fix      # apply auto-fixable migrations
#   bash scripts/refinery-doctor.sh --check embed-model  # one check only
#
# Exit: 0 if all clean, 1 if pending migrations. With --fix, after applying it re-runs the
# same checks without --fix and exits with that result: 0 = every fix held, 1 = still pending.
# Final stdout line: DOCTOR: ok  or  DOCTOR: N migration(s) available
#   (--fix: "DOCTOR: N migration(s) applied" then the recheck's own final line, or
#    "DOCTOR: still pending after --fix")

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$REPO_ROOT/.env"

FIX_MODE=false
ONLY_CHECK=""
i=1
while [[ $i -le $# ]]; do
    arg="${!i}"
    case "$arg" in
        --fix)   FIX_MODE=true ;;
        --check)
            i=$((i + 1))
            ONLY_CHECK="${!i:-}"
            ;;
        -h|--help)
            sed -n '1,13p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) printf 'Unknown arg: %s\n' "$arg" >&2; exit 2 ;;
    esac
    i=$((i + 1))
done

step()       { printf '\n==> %s\n' "$*" >&2; }
ok()         { printf '    OK  %s\n' "$*" >&2; }
migration()  { printf '    MIGRATION AVAILABLE  %s\n' "$*" >&2; }
fixed()      { printf '    FIXED  %s\n' "$*" >&2; }
info()       { printf '    INFO  %s\n' "$*" >&2; }
suggest()    { printf '        fix: %s\n' "$*" >&2; }

migrations_pending=0
fixes_failed=0   # a fix step that reported FAILED: --fix exits 1 even if the recheck is clean
first_pending=""

record_migration() {
    migrations_pending=$((migrations_pending + 1))
    [[ -z "$first_pending" ]] && first_pending="$1"
}

# Atomic .env write: backup → write to tmp → rename
# Usage: atomic_env_write <new_content_string>
atomic_env_write() {
    local new_content="$1"
    cp "$ENV_FILE" "${ENV_FILE}.bak"
    printf '%s' "$new_content" > "${ENV_FILE}.tmp"
    mv "${ENV_FILE}.tmp" "$ENV_FILE"
}

# ── checks ───────────────────────────────────────────────────────────────────

run_check() {
    local name="$1"
    # jcodemunch-scope was generalised to mcp-scope; keep the old name working.
    [[ "$ONLY_CHECK" == jcodemunch-scope ]] && ONLY_CHECK=mcp-scope
    [[ -n "$ONLY_CHECK" && "$ONLY_CHECK" != "$name" ]] && return
    "check_${name//-/_}"
}

check_embed_model() {
    step "embed-model — JCODEMUNCH_EMBED_MODEL in .env"
    if [[ ! -f "$ENV_FILE" ]]; then
        info ".env not found — skipping"
        return
    fi
    if grep -q '^JCODEMUNCH_EMBED_MODEL=' "$ENV_FILE" 2>/dev/null; then
        ok "already set"
        return
    fi
    local model_path="$HOME/.code-index/models/all-MiniLM-L6-v2"
    if [[ ! -d "$model_path" ]]; then
        migration "JCODEMUNCH_EMBED_MODEL missing from .env and model not found at $model_path"
        suggest "download model first: bash $REPO_ROOT/scripts/download-model.sh"
        record_migration "embed-model"
        return
    fi
    migration "JCODEMUNCH_EMBED_MODEL missing from .env (model present at $model_path)"
    suggest "append: echo 'JCODEMUNCH_EMBED_MODEL=all-MiniLM-L6-v2' >> $ENV_FILE"
    record_migration "embed-model"
    if [[ "$FIX_MODE" == true ]]; then
        local current
        current="$(cat "$ENV_FILE")"
        [[ "${current: -1}" != $'\n' ]] && current+=$'\n'
        current+="JCODEMUNCH_EMBED_MODEL=all-MiniLM-L6-v2"$'\n'
        atomic_env_write "$current"
        fixed "appended JCODEMUNCH_EMBED_MODEL=all-MiniLM-L6-v2 to .env (backup: .env.bak)"
    fi
}

# A local- or project-scope entry for a stack server shadows the user-scope one for
# that project (local > project > user), so a stale copy silently runs an old command
# or a dead path there. `claude mcp list` prints no scope (the old jcodemunch-only
# grep for "local" in it could never match); `claude mcp get <name>` prints the
# winning one ("Scope: Local config ..."), so ask it per server, from the stack repo
# and from the directory the doctor was run in.
STACK_MCP_SERVERS="jcodemunch jdatamunch jdocmunch serena duckdb"

check_mcp_scope() {
    step "mcp-scope — stack servers registered only at user scope"
    if ! command -v claude &>/dev/null; then
        info "claude binary not found — skipping"
        return
    fi
    local dirs=("$REPO_ROOT") found="" dir name scope out
    [[ "$PWD" != "$REPO_ROOT" ]] && dirs+=("$PWD")
    for dir in "${dirs[@]}"; do
        for name in $STACK_MCP_SERVERS; do
            out=$(cd "$dir" && claude mcp get "$name" 2>/dev/null) || continue
            scope=$(printf '%s\n' "$out" | sed -nE 's/^[[:space:]]*Scope:[[:space:]]*(Local|Project).*/\1/p' | head -n 1)
            [[ -n "$scope" ]] && found+="${scope,,}"$'\t'"$dir"$'\t'"$name"$'\n'
        done
    done
    found="${found%$'\n'}"

    if [[ -z "$found" ]]; then
        ok "no local/project entry shadows a stack server ($STACK_MCP_SERVERS)"
        return
    fi

    while IFS=$'\t' read -r scope dir name; do
        migration "$name registered at $scope scope in $dir (shadows user scope there)"
        suggest "run: (cd '$dir' && claude mcp remove $name -s $scope)"
    done <<< "$found"
    record_migration "mcp-scope"

    if [[ "$FIX_MODE" == true ]]; then
        while IFS=$'\t' read -r scope dir name; do
            (cd "$dir" && claude mcp remove "$name" -s "$scope" >/dev/null 2>&1) \
                && fixed "removed $name from $scope scope in $dir" \
                || info "claude mcp remove $name -s $scope (in $dir) exited non-zero"
        done <<< "$found"
    fi
}

# jdocmunch-watch summaries-off drop-in (upstream jdocmunch-mcp#120). healthcheck.sh
# asserts the effective ExecStart; this restores the file. Not applicable (ok) when the
# watcher unit isn't installed.
check_jdocmunch_watch_dropin() {
    step "jdocmunch-watch-dropin — watcher runs with --no-ai-summaries"
    local helper="$SCRIPT_DIR/jdocmunch-watch-dropin.sh" state
    state=$(bash "$helper" check 2>/dev/null | tail -n 1)
    case "$state" in
        no-unit) info "jdocmunch-watch unit not installed — skipping" ;;
        present) ok "--no-ai-summaries set for jdocmunch-watch" ;;
        missing)
            migration "jdocmunch-watch drop-in missing — watcher reindex would send local-only corpora to a remote summarizer"
            suggest "run: $0 --fix   # or: bash $helper install"
            record_migration "jdocmunch-watch-dropin"
            if [[ "$FIX_MODE" == true ]]; then
                state=$(bash "$helper" install | tail -n 1)
                [[ "$state" == installed ]] \
                    && fixed "wrote jdocmunch-watch drop-in, reloaded systemd" \
                    || info "drop-in install returned '${state:-nothing}'"
            fi
            ;;
        *) info "check failed (helper output: ${state:-none}) — skipping" ;;
    esac
}

# Takes the hooks of one event whose command contains every given text out of settings.json; the rest stays as it is.
# Prints absent, registered (dry run), fixed or unreadable.
remove_settings_hook() {  # settings-file event text...
    python3 - "$1" "$FIX_MODE" "${@:2}" <<'PY'
import json, os, shutil, sys
path, fix, event, parts = sys.argv[1], sys.argv[2] == "true", sys.argv[3], sys.argv[4:]
try:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
except (OSError, ValueError) as e:
    print(f"unreadable {e}")
    sys.exit(0)
hooks = data.get("hooks") or {}
def ours(h):
    return all(p in h.get("command", "") for p in parts)
groups = hooks.get(event) or []
if not any(ours(h) for g in groups for h in g.get("hooks", [])):
    print("absent")
    sys.exit(0)
if not fix:
    print("registered")
    sys.exit(0)
kept = []
for g in groups:
    rest = [h for h in g.get("hooks", []) if not ours(h)]
    if rest or not g.get("hooks"):
        kept.append({**g, "hooks": rest} if g.get("hooks") else g)
if kept:
    hooks[event] = kept
else:
    del hooks[event]
shutil.copy2(path, path + ".bak")
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
os.replace(tmp, path)
print("fixed")
PY
}

# jcodemunch's hook-sessionstart shows "restored" state after a compaction or resume. It reads one journal that
# every session on the host writes, with no session id, so it shows whichever session searched last: 26 of 34
# snapshots in the 14 days to 2027-01-01 were another session's, some from another project (jcodemunch 1.108.572,
# cli/hooks/snapshot.py). This check added the hook until then; now it takes it out. A session that wants its own
# state calls get_session_snapshot.
check_jcodemunch_sessionstart() {
    step "jcodemunch-sessionstart — no hook that shows another session's state"
    local settings="$HOME/.claude/settings.json"
    if [[ ! -f "$settings" ]]; then
        info "settings.json not found — skipping"
        return
    fi
    local state
    state=$(remove_settings_hook "$settings" SessionStart "jcodemunch-mcp" " hook-sessionstart")
    case "$state" in
        absent)        ok "jcodemunch's hook-sessionstart isn't registered" ;;
        unreadable*)   info "settings.json ${state} — skipping" ;;
        registered|fixed)
            migration "jcodemunch hook-sessionstart shows another session's state after a compaction or resume"
            suggest "run: $0 --fix   # removes that one SessionStart entry"
            record_migration "jcodemunch-sessionstart"
            [[ "$state" == fixed ]] && fixed "removed jcodemunch hook-sessionstart (backup: ${settings}.bak)"
            ;;
        *) info "check failed (python3 output: ${state:-none}) — skipping" ;;
    esac
}

# pr-check.sh is a Stop hook from June 2026 that no installer writes. It told the person at the screen to run
# `gh pr create`, 1,260 times in the 30 days to 2027-01-01. On a repo whose origin is Gitea it asks GitHub for
# the open PR, finds none and always speaks. unpushed-warn covers the useful half.
check_pr_check_hook() {
    step "pr-check-hook — no Stop hook that asks for a GitHub PR at every stop"
    local settings="$HOME/.claude/settings.json"
    if [[ ! -f "$settings" ]]; then
        info "settings.json not found — skipping"
        return
    fi
    local state
    # no slash in front: Git Bash would turn it into a Windows path
    state=$(remove_settings_hook "$settings" Stop "hooks/discipline/pr-check.sh")
    case "$state" in
        absent)      ok "pr-check.sh isn't registered" ;;
        unreadable*) info "settings.json ${state} — skipping" ;;
        registered|fixed)
            migration "the leftover pr-check.sh Stop hook asks for a GitHub PR at every stop"
            suggest "run: $0 --fix   # removes that one Stop entry, the file stays"
            record_migration "pr-check-hook"
            [[ "$state" == fixed ]] && fixed "removed the pr-check.sh Stop hook (backup: ${settings}.bak)"
            ;;
        *) info "check failed (python3 output: ${state:-none}) — skipping" ;;
    esac
}

# The "STANDING INSTRUCTION" prompt hooks are a person's own entries; no installer writes them. Claude Code runs
# them for automated notices too: 2,792 of 5,285 times in the 14 days to 2027-01-01. This puts a test for a notice
# in front of each and leaves its words alone. When grep can't tell, the reminder prints.
check_standing_reminders() {
    step "standing-reminders — prompt reminders stay silent on automated notices"
    local settings="$HOME/.claude/settings.json"
    if [[ ! -f "$settings" ]]; then
        info "settings.json not found — skipping"
        return
    fi
    local state
    state=$(python3 - "$settings" "$FIX_MODE" <<'PY'
import json, os, shutil, sys
path, fix = sys.argv[1], sys.argv[2] == "true"
TEST = """grep -qE '"prompt": *"(<task-notification>|\\[SYSTEM NOTIFICATION)' || """
try:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
except (OSError, ValueError) as e:
    print(f"unreadable {e}")
    sys.exit(0)
todo = [h for g in (data.get("hooks") or {}).get("UserPromptSubmit") or [] for h in g.get("hooks", [])
        if h.get("command", "").startswith("echo 'STANDING INSTRUCTION")]
if not todo:
    print("done")
    sys.exit(0)
if not fix:
    print("open")
    sys.exit(0)
for h in todo:
    h["command"] = TEST + h["command"]
shutil.copy2(path, path + ".bak")
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
os.replace(tmp, path)
print("fixed")
PY
)
    case "$state" in
        done)        ok "no reminder that also prints on notices" ;;
        unreadable*) info "settings.json ${state} — skipping" ;;
        open|fixed)
            migration "the STANDING INSTRUCTION reminders print on automated notices too"
            suggest "run: $0 --fix   # adds a test for a notice in front of each"
            record_migration "standing-reminders"
            [[ "$state" == fixed ]] && fixed "reminders stay silent on notices (backup: ${settings}.bak)"
            ;;
        *) info "check failed (python3 output: ${state:-none}) — skipping" ;;
    esac
}

check_claude_md_sync() {
    step "claude-md-sync — ~/.claude/CLAUDE.md vs repo CLAUDE.md"
    local repo_src="$REPO_ROOT/CLAUDE.md"
    local installed="$HOME/.claude/CLAUDE.md"

    if [[ ! -f "$repo_src" ]]; then
        info "repo CLAUDE.md not found — skipping"
        return
    fi
    if [[ ! -f "$installed" ]]; then
        migration "~/.claude/CLAUDE.md not present"
        suggest "run: cp $repo_src $installed"
        record_migration "claude-md-sync"
        if [[ "$FIX_MODE" == true ]]; then
            # No set -e here: report FIXED only when the copy really happened.
            if mkdir -p "$(dirname "$installed")" && cp "$repo_src" "$installed"; then
                fixed "copied $repo_src → $installed"
            else
                printf '    FAILED  copy to %s\n' "$installed" >&2
                fixes_failed=$((fixes_failed + 1))
            fi
        fi
        return
    fi

    local sum_cmd
    if command -v sha256sum &>/dev/null; then
        sum_cmd="sha256sum"
    elif command -v shasum &>/dev/null; then
        sum_cmd="shasum -a 256"
    else
        info "no sha256 tool found — skipping sync check"
        return
    fi

    # The installed copy legitimately diverges from the repo copy: dream.sh appends
    # an auto-generated playbook section to ~/.claude/CLAUDE.md only. Comparing whole
    # files therefore reports drift on every run and never reaches "in sync".
    # Compare only the routing-policy prefix, i.e. everything before the marker.
    #
    # MARKER IS DEFINED IN features/dreaming/dream.sh (see its `marker =` line).
    # If you change it there, change it here — the two are not linked, and a mismatch
    # silently restores the whole-file comparison and the permanent-drift bug.
    local dream_marker='## Dreaming Notes (auto-generated)'

    # Print the file up to (not including) the marker line; no marker => whole file.
    # Trailing blank lines are stripped: --fix writes "<prefix>\n<marker>...", so the
    # installed copy carries a separator blank line the repo copy has no reason to
    # have. Without this normalization the two prefixes differ by that one line and
    # the permanent-drift bug returns in a form that looks identical to a real diff.
    _policy_prefix() {
        awk -v m="$dream_marker" 'index($0, m) == 1 { exit } { print }' "$1" \
        | awk '{ l[NR] = $0 }
               END { n = NR
                     while (n > 0 && l[n] == "") n--
                     for (i = 1; i <= n; i++) print l[i] }'
    }

    local repo_sum installed_sum
    repo_sum=$(_policy_prefix "$repo_src" | $sum_cmd | awk '{print $1}')
    installed_sum=$(_policy_prefix "$installed" | $sum_cmd | awk '{print $1}')

    if [[ "$repo_sum" == "$installed_sum" ]]; then
        ok "in sync (routing policy; Dreaming Notes excluded)"
        return
    fi

    migration "~/.claude/CLAUDE.md routing policy differs from repo (repo: ${repo_sum:0:12}… installed: ${installed_sum:0:12}…)"
    suggest "run: $0 --fix   # replaces policy prefix, preserves Dreaming Notes"
    # .claude/settings.json excludes the repo copy from auto-load (claudeMdExcludes) so
    # sessions here don't pay for the policy twice. They therefore run on the
    # INSTALLED copy: drift here means this repo's own sessions are on the old policy.
    info "sessions in this repo load only ~/.claude/CLAUDE.md (claudeMdExcludes) — fix the drift"
    record_migration "claude-md-sync"

    if [[ "$FIX_MODE" == true ]]; then
        cp "$installed" "${installed}.bak"
        # Rebuild as: repo policy prefix + the installed copy's Dreaming Notes tail.
        # A plain `cp repo_src installed` would discard playbooks that exist nowhere else.
        local tmp
        tmp=$(mktemp "${installed}.XXXXXX") || { info "mktemp failed — skipping fix"; return; }
        _policy_prefix "$repo_src" > "$tmp"
        if grep -qF "$dream_marker" "$installed"; then
            printf '\n' >> "$tmp"
            awk -v m="$dream_marker" 'index($0, m) == 1 { f = 1 } f' "$installed" >> "$tmp"
        fi
        mv "$tmp" "$installed"
        fixed "updated ~/.claude/CLAUDE.md policy prefix, Dreaming Notes preserved (backup: ${installed}.bak)"
    fi
}

# dcup (Docker port registry) on PATH + its PreToolUse guard registered in
# ~/.claude/settings.json, both pointing at this checkout's features/dcup/.
check_dcup_guard() {
    step "dcup-guard — dcup linked and its PreToolUse guard registered"
    local installer="$REPO_ROOT/features/dcup/install.sh" state
    if [[ ! -f "$installer" ]]; then
        info "features/dcup/install.sh not found — skipping"
        return
    fi
    state=$(bash "$installer" --check 2>/dev/null | tail -n 1)
    case "$state" in
        installed) ok "dcup guard registered and ~/.local/bin/dcup linked" ;;
        missing)
            migration "dcup guard hook or ~/.local/bin/dcup missing — docker port claims can bypass the registry"
            suggest "run: $0 --fix   # or: bash $installer"
            record_migration "dcup-guard"
            if [[ "$FIX_MODE" == true ]]; then
                if bash "$installer" >&2; then
                    fixed "dcup installed (restart Claude Code to load the hook)"
                else
                    info "dcup install failed — run: bash $installer"
                fi
            fi
            ;;
        *) info "check failed (installer output: ${state:-none}) — skipping" ;;
    esac
}

check_context_pct() {
    step "context-pct — context status line and prompt hook"
    local helper="$SCRIPT_DIR/context_pct/install_settings.py" state
    state=$(python3 "$helper" check) || { info "context-pct settings check failed"; return; }
    if [[ "$state" == installed ]]; then
        ok "context status line and prompt hook registered"
        return
    fi
    migration "context status line or prompt hook missing or out of date"
    suggest "run: $0 --fix --check context-pct"
    record_migration "context-pct"
    if [[ "$FIX_MODE" == true ]]; then
        if python3 "$helper" install; then
            fixed "context-pct installed (restart Claude Code to load settings)"
        else
            info "context-pct settings install failed"
        fi
    fi
}

check_agy_file_guard() {
    step "agy-file-guard — Antigravity PreToolUse hook"
    if ! command -v agy >/dev/null 2>&1 && [[ ! -x "$HOME/.local/bin/agy" ]]; then
        info "agy not installed — skipping"
        return
    fi
    local feature="$REPO_ROOT/features/antigravity" state
    if state=$(python3 "$feature/check_file_guard.py" 2>&1); then
        ok "agy file guard denied the sample read"
        return
    fi
    migration "agy file guard unhealthy: $state"
    suggest "run: $0 --fix --check agy-file-guard"
    record_migration "agy-file-guard"
    if [[ "$FIX_MODE" == true ]]; then
        if python3 "$feature/install_hooks.py" &&
            state=$(python3 "$feature/check_file_guard.py" 2>&1); then
            fixed "agy file guard denied the sample read after reinstall"
        else
            info "agy file guard repair failed: $state"
        fi
    fi
}

check_invention_guard() {
    step "invention-guard — anatomy-lab inventions PreToolUse hook"
    local helper="$SCRIPT_DIR/invention_guard_install.py" state
    state=$(python3 "$helper" check) || { info "invention-guard check failed"; return; }
    case "$state" in
        installed) ok "invention-guard symlinked and in PreToolUse" ;;
        worktree) info "invention-guard: run doctor from the main checkout to check or fix this guard" ;;
        missing)
            migration "invention-guard symlink or PreToolUse entry missing — anatomy-lab inventions unguarded"
            suggest "run: $0 --fix --check invention-guard"
            record_migration "invention-guard"
            if [[ "$FIX_MODE" == true ]]; then
                state=$(python3 "$helper" install) || true
                [[ "$state" == installed ]] \
                    && fixed "invention-guard installed (restart Claude Code to load the hook)" \
                    || info "invention-guard install returned '${state:-nothing}'"
            fi
            ;;
        blocked)
            info "a regular file sits at ~/.claude/hooks/guardrails/invention-guard.py — not touched; look, then remove it and rerun --fix"
            record_migration "invention-guard"
            ;;
        unreadable)
            info "~/.claude/settings.json is unreadable or has an invalid hook structure — not touched"
            record_migration "invention-guard"
            ;;
        *) info "check failed (helper output: ${state:-none}) — skipping" ;;
    esac
}

check_action_guard() {
    step "action-guard — PreToolUse hook"
    local helper="$SCRIPT_DIR/action_guard_install.py" state
    state=$(python3 "$helper" check) || { info "action-guard check failed"; return; }
    case "$state" in
        installed) ok "action-guard symlinked and in PreToolUse" ;;
        worktree) info "action-guard: run doctor from the main checkout to check or fix this guard" ;;
        missing)
            migration "action-guard symlink or PreToolUse entry missing — actions unguarded"
            suggest "run: $0 --fix --check action-guard"
            record_migration "action-guard"
            if [[ "$FIX_MODE" == true ]]; then
                state=$(python3 "$helper" install) || true
                [[ "$state" == installed ]] \
                    && fixed "action-guard installed (restart Claude Code to load the hook)" \
                    || info "action-guard install returned '${state:-nothing}'"
            fi
            ;;
        blocked)
            info "a regular file sits at ~/.claude/hooks/guardrails/action-guard.py — not touched; look, then remove it and rerun --fix"
            record_migration "action-guard"
            ;;
        unreadable)
            info "~/.claude/settings.json is unreadable or has an invalid hook structure — not touched"
            record_migration "action-guard"
            ;;
        *) info "check failed (helper output: ${state:-none}) — skipping" ;;
    esac
}

check_env_placeholders() {
    step "env-placeholders — template values in .env"
    if [[ ! -f "$ENV_FILE" ]]; then
        info ".env not found — skipping"
        return
    fi
    local placeholder_patterns=('your-' 'changeme' 'PLACEHOLDER' 'TODO' 'xxx' 'example\.com' '<your')
    local found_lines=()
    for pattern in "${placeholder_patterns[@]}"; do
        while IFS= read -r line; do
            [[ "$line" =~ ^[[:space:]]*# ]] && continue
            [[ -z "${line// }" ]] && continue
            found_lines+=("$line")
        done < <(grep -iE "$pattern" "$ENV_FILE" 2>/dev/null || true)
    done

    if [[ "${#found_lines[@]}" -eq 0 ]]; then
        ok "no placeholder values detected"
        return
    fi

    migration "${#found_lines[@]} line(s) look like unfilled template placeholders"
    for line in "${found_lines[@]}"; do
        local key="${line%%=*}"
        suggest "review: $key  (value looks like a placeholder)"
    done
    record_migration "env-placeholders"
    info "this check is report-only — fill in real values manually"
}

# Alt+V image paste. Terminals that swallow Ctrl+V (Tabby) never let it reach Claude
# Code; a second binding fixes that. Merged into the user's file, never overwritten, and
# an alt+v already bound to something else is left alone.
check_keybindings() {
    step "keybindings — Alt+V pastes images (for terminals that eat Ctrl+V)"
    local helper="$SCRIPT_DIR/keybindings-merge.py" state
    state=$(python3 "$helper" check 2>/dev/null | tail -n 1)
    case "$state" in
        present) ok "alt+v → chat:imagePaste in ~/.claude/keybindings.json" ;;
        taken)   info "alt+v is bound to something else in Chat — left alone" ;;
        missing)
            migration "alt+v image-paste binding missing from ~/.claude/keybindings.json"
            suggest "run: $0 --fix   # or: python3 $helper merge"
            record_migration "keybindings"
            if [[ "$FIX_MODE" == true ]]; then
                state=$(python3 "$helper" merge | tail -n 1)
                [[ "$state" == merged ]] \
                    && fixed "added alt+v → chat:imagePaste (other bindings kept; backup .bak)" \
                    || info "merge returned '${state:-nothing}'"
            fi
            ;;
        unreadable) info "~/.claude/keybindings.json isn't valid JSON — not touched" ;;
        *) info "check failed (helper output: ${state:-none}) — skipping" ;;
    esac
}

# Projects speak to William through qf-voice (or scripts/qf-alert.sh), so the voice is set once in
# ~/.config/qf-voice/config.toml. Report-only: a direct spd-say/espeak call is moved by hand or allowlisted.
check_speech_guard() {
    step "speech-guard — projects speak via qf-voice / qf-alert.sh, not spd-say/espeak directly"
    local out rc=0 line
    out=$(python3 "$SCRIPT_DIR/speech_guard.py" 2>&1) || rc=$?
    case "$rc" in
        0)
            while IFS= read -r line; do
                case "$line" in OK*) ok "${line#OK }" ;; *) info "$line" ;; esac
            done <<< "$out"
            ;;
        1)
            migration "direct speech calls found (the voice must come from qf-voice's config)"
            while IFS= read -r line; do suggest "$line"; done <<< "$out"
            record_migration "speech-guard"
            info "report-only: call \`qf-voice [--id X] -- TEXT\` or scripts/qf-alert.sh, or allowlist in config/speech-guard-allow.txt"
            ;;
        *) info "speech guard couldn't run (rc $rc): ${out:-no output}" ;;
    esac
}

# Every hooks/discipline/*.sh (minus config/discipline-hooks-unwired.txt) must be linked into
# ~/.claude/hooks/discipline and named in settings.json. 12-16: handoff-watch-check.sh was merged but never
# linked or wired, and doctor said OK (q116). --fix runs the installer's own code, install-discipline-hooks.sh.
# Where the installer wires each hook: "<hook> <Event>" for every `.hooks.<Event> += [` block naming it.
_discipline_events() {
    awk 'match($0, /\.hooks\.[A-Za-z]+ \+=/) { ev = substr($0, RSTART + 7, RLENGTH - 10) }
         match($0, /hooks\/discipline\/[A-Za-z0-9_.-]+\.sh/) { print substr($0, RSTART + 17, RLENGTH - 17), ev }' \
        "$1" | sort -u
}

_discipline_gaps() {
    local hooks_dir="$1" claude="$2" unwired_file="$3" installer="$4" skip map f name ev events
    skip=$(sed 's/#.*//' "$unwired_file" 2>/dev/null | awk 'NF { print $1 }')
    map=$(_discipline_events "$installer")
    for f in "$hooks_dir"/*.sh; do
        [[ -f "$f" ]] || continue
        name=$(basename "$f")
        grep -qxF -- "$name" <<< "$skip" && continue
        [[ -e "$claude/hooks/discipline/$name" ]] || printf '%s: not linked\n' "$name"
        events=$(awk -v n="$name" '$1 == n { print $2 }' <<< "$map")
        if [[ -z "$events" ]]; then   # the installer has no block for it: wired anywhere is all we can check
            grep -qF -- "hooks/discipline/$name" "$claude/settings.json" 2>/dev/null || printf '%s: not wired\n' "$name"
            continue
        fi
        # Codex r1 on #766: a raw grep passed a guard wired under the wrong event. Check each expected event.
        for ev in $events; do
            jq -e --arg ev "$ev" --arg n "hooks/discipline/$name" \
                '[.hooks[$ev][]?.hooks[]?.command // ""] | any(contains($n))' "$claude/settings.json" >/dev/null 2>&1 \
                || printf '%s: not wired under %s\n' "$name" "$ev"
        done
    done
}

check_discipline_hooks() {
    step "discipline-hooks — every hooks/discipline/*.sh linked into ~/.claude/hooks/discipline and wired"
    local repo hooks_dir claude unwired_file installer gaps line out rc=0
    repo="$(cd "$SCRIPT_DIR/.." && pwd)"
    hooks_dir="${DISCIPLINE_HOOKS_DIR:-$repo/hooks/discipline}"
    claude="${CLAUDE_HOME:-$HOME/.claude}"
    unwired_file="$repo/config/discipline-hooks-unwired.txt"
    installer="$repo/scripts/install-discipline-hooks.sh"
    gaps=$(_discipline_gaps "$hooks_dir" "$claude" "$unwired_file" "$installer")
    if [[ -z "$gaps" ]]; then
        ok "all discipline hooks linked and wired (intentionally unwired: config/discipline-hooks-unwired.txt)"
        return
    fi
    migration "$(grep -c . <<< "$gaps") discipline hook gap(s)"
    while IFS= read -r line; do suggest "$line"; done <<< "$gaps"
    record_migration "discipline-hooks"
    if [[ "$FIX_MODE" != true ]]; then
        suggest "run: $0 --fix --check discipline-hooks   # or: bash $repo/scripts/install-discipline-hooks.sh"
        return
    fi
    out=$(bash "$installer" 2>&1) || rc=$?
    if [[ "$rc" -ne 0 ]]; then   # Codex r1 on #766: never FIXED after a failed installer (e.g. fail-closed step)
        printf '    FAILED  install-discipline-hooks.sh exited %s: %s\n' "$rc" "$(tail -n 3 <<< "$out" | tr '\n' ' ')" >&2
        fixes_failed=$((fixes_failed + 1))
        return
    fi
    gaps=$(_discipline_gaps "$hooks_dir" "$claude" "$unwired_file" "$installer")
    if [[ -z "$gaps" ]]; then
        fixed "linked and wired by scripts/install-discipline-hooks.sh"
        return
    fi
    while IFS= read -r line; do
        info "$line — install-discipline-hooks.sh does not wire it: add its block there, or list it in config/discipline-hooks-unwired.txt with the reason"
    done <<< "$gaps"
}

# ── run ──────────────────────────────────────────────────────────────────────

run_check embed-model
run_check mcp-scope
run_check jcodemunch-sessionstart
run_check standing-reminders
run_check pr-check-hook
run_check jdocmunch-watch-dropin
run_check claude-md-sync
run_check dcup-guard
run_check context-pct
run_check agy-file-guard
run_check invention-guard
run_check action-guard
run_check env-placeholders
run_check keybindings
run_check speech-guard
run_check discipline-hooks

# ── summary ──────────────────────────────────────────────────────────────────

printf '\n'
if [[ "$migrations_pending" -eq 0 ]]; then
    printf 'DOCTOR: ok\n'
    exit 0
else
    if [[ "$FIX_MODE" == true ]]; then
        printf 'DOCTOR: %d migration(s) applied\n' "$migrations_pending"
        # A fix counts only if it held: re-run the same checks report-only and use that rc.
        recheck=()
        [[ -n "$ONLY_CHECK" ]] && recheck=(--check "$ONLY_CHECK")
        printf '\n==> recheck without --fix\n' >&2
        recheck_rc=0
        bash "$SCRIPT_DIR/refinery-doctor.sh" "${recheck[@]}" || recheck_rc=$?
        if [[ "$fixes_failed" -gt 0 ]]; then
            printf 'DOCTOR: %d fix step(s) FAILED during --fix\n' "$fixes_failed"
            exit 1
        fi
        if [[ "$recheck_rc" -eq 0 ]]; then
            exit 0
        fi
        printf 'DOCTOR: still pending after --fix (recheck exited %d)\n' "$recheck_rc"
        exit 1
    else
        printf 'DOCTOR: %d migration(s) available (run --fix to apply)\n' "$migrations_pending"
    fi
    exit 1
fi
