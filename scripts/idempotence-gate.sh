#!/usr/bin/env bash
# Run the installers twice in a clean container and compare their output.
# Usage: scripts/idempotence-gate.sh [--worktree] (default: pack HEAD).
# Full log: state/idempotence-gate.log. Exit 0 pass, 1 fail, 2 could not run.

set -uo pipefail

# ── inside the container ─────────────────────────────────────────────────────
if [[ "${1:-}" == "--inside" ]]; then
    set -e
    trap 'chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /gate /root/.cache/uv 2>/dev/null || true' EXIT
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null
    apt-get install -y -qq python3 git curl ca-certificates jq cron build-essential \
        >/dev/null
    mkdir -p /root/Uncle-J-s-Refinery
    tar -xf /gate/src.tar -C /root/Uncle-J-s-Refinery
    cd /root/Uncle-J-s-Refinery
    git init -q
    git add -A
    git -c user.email=gate@local -c user.name=gate commit -qm gate

    cat > /usr/local/bin/claude <<'SHIM_CLAUDE'
#!/usr/bin/env bash
printf '%s\n' "$*" >> /gate/claude-calls.log
exit 0
SHIM_CLAUDE
    chmod +x /usr/local/bin/claude

    # Shims so more feature installers can run here (STANDARDS installers-idempotent, 2026-12-06). They exist
    # only in this throwaway container.
    # gh: repo-scout checks `gh auth status`.
    printf '#!/usr/bin/env bash\nexit 0\n' > /usr/local/bin/gh && chmod +x /usr/local/bin/gh
    # journalctl: cron-catchup reads the boot list; a container has no journal.
    printf '#!/usr/bin/env bash\necho "[]"\n' > /usr/local/bin/journalctl && chmod +x /usr/local/bin/journalctl
    # systemctl: github-webhook installs a user service; a container has no systemd to start it.
    printf '#!/usr/bin/env bash\nexit 0\n' > /usr/local/bin/systemctl && chmod +x /usr/local/bin/systemctl
    # curl: answer that service's health check, and answer Telegram API calls with a fake success, so telegram-gateway's getMe check passes and
    # telegram-notify's test message never leaves the container. Every other URL goes to the real curl.
    # The installers pass the URL either as an argument or as curl config on stdin (`-K -`, which keeps the
    # token off argv), so the shim reads that config too before deciding.
    real_curl=$(command -v curl)
    cat > /usr/local/bin/curl <<SHIM_CURL
#!/usr/bin/env bash
cfg=""
prev=""
for a in "\$@"; do
    if [ "\$prev" = "-K" ] && [ "\$a" = "-" ]; then cfg=\$(cat); fi
    prev="\$a"
done
case " \$* \$cfg" in
    *localhost:9000/health*) echo OK; exit 0 ;;
    *api.telegram.org*) echo '{"ok":true,"result":{"username":"fake_gate_bot","message_id":1}}'; exit 0 ;;
esac
if [ -n "\$cfg" ]; then printf '%s\n' "\$cfg" | $real_curl "\$@"; exit \$?; fi
exec $real_curl "\$@"
SHIM_CURL
    chmod +x /usr/local/bin/curl
    # antigravity syncs MCP servers from ~/.claude.json, which the claude shim never creates.
    [ -f /root/.claude.json ] || printf '{"mcpServers":{}}\n' > /root/.claude.json
    # Fake Telegram secrets in this copy's .env (telegram-notify, telegram-gateway and repo-scout read the file).
    [ -f .env ] || printf 'TELEGRAM_BOT_TOKEN=0000000000:FAKE-TOKEN-FOR-IDEMPOTENCE-GATE\nTELEGRAM_CHAT_ID=0000000000\n' > .env

    # install.sh sections 6b2–6b5. Run tool-recipes explicitly even when
    # install.sh skips it because just is absent. Every features/*/install.sh is here
    # (tests/test_idempotence_gate.py compares this list with the repo).
    feature_installers=(
        features/dcup/install.sh
        features/tool-recipes/install.sh
        features/product-quality/install.sh
        features/prompt-triggers/install.sh
        features/dreaming/install.sh
        features/session-stats/install.sh
        features/antigravity/install.sh
        features/cron-catchup/install.sh
        features/repo-scout/install.sh
        features/telegram-gateway/install.sh
        features/auto-skill/install.sh
        features/skill-manager/install.sh
        features/telegram-notify/install.sh
        features/gemini-integration/install.sh
        features/codex/install.sh
        features/stack-alerts/install.sh
        features/ralph-cron/install.sh
        features/github-webhook/install.sh
    )
    # Answers for the installers that ask questions (lib/feature-helpers.sh prompt_value).
    printf '# gate\n' > /root/prd.md
    answers=(NON_INTERACTIVE=1 TELEGRAM_BOT_TOKEN=0000000000:FAKE-TOKEN-FOR-IDEMPOTENCE-GATE
             TELEGRAM_CHAT_ID=0000000000 RALPH_PRD=/root/prd.md
             WEBHOOK_PUBLIC_URL=https://gate.invalid GITHUB_REPO=gate/gate)

    run_installer() {
        local rc=0
        printf '\n==> Run %s: %s\n' "$run" "$*"
        "$@" </dev/null || rc=$?
        if (( rc != 0 )); then
            printf 'DIFF: run %s: %s exited %s\n' "$run" "$*" "$rc" >> /gate/differences
        fi
    }

    start=$(date +%s)
    : > /gate/differences
    for run in 1 2; do
        : > /gate/claude-calls.log
        run_installer ./install.sh --non-interactive --skip-optional
        run_installer bash install-reliability.sh
        for installer in "${feature_installers[@]}"; do
            run_installer env "${answers[@]}" bash "$installer"
        done

        snapshot="/gate/run-$run"
        mkdir "$snapshot"
        git status --porcelain --untracked-files=all > "$snapshot/git-status.txt"
        if ! LC_ALL=C crontab -l > "$snapshot/crontab.txt" 2> /gate/cron-error; then
            if ! grep -qx 'no crontab for root' /gate/cron-error; then
                cat /gate/cron-error >&2
                exit 2
            fi
        fi
        cp /gate/claude-calls.log "$snapshot/claude-calls.log"
        python3 /gate/idempotence_compare.py --capture /root/.claude "$snapshot"
        # What the installers write elsewhere: Codex's config, user services, and the answers kept in .env.
        python3 /gate/idempotence_compare.py --capture-other "$snapshot" \
            /root/.codex /root/.config/systemd/user /root/Uncle-J-s-Refinery/.env
    done

    printf '\n==> Run 2 Claude shim calls\n'
    cat /gate/run-2/claude-calls.log
    rc=0
    python3 /gate/idempotence_compare.py /gate/run-1 /gate/run-2 > /gate/comparison || rc=$?
    cat /gate/comparison
    if (( rc > 1 )); then
        exit 2
    fi
    # Count only finding headers. Unified diff payload lines carry diff prefixes.
    grep '^DIFF: ' /gate/comparison >> /gate/differences || [[ $? -eq 1 ]]
    cat /gate/differences
    echo "$(( $(date +%s) - start ))" > /gate/seconds
    exit 0
fi

# ── on the host ──────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
IMAGE="${GATE_IMAGE:-debian:bookworm-slim}"
CACHE="${GATE_CACHE:-$HOME/.cache/uncle-j-install-gate}"
LOG="$REPO_ROOT/state/idempotence-gate.log"

blocked() {
    echo "GATE: blocked — $*"
    exit 2
}

case "${1:-}" in
    ""|--worktree) ;;
    *) blocked "usage: $0 [--worktree]" ;;
esac

if ! command -v docker >/dev/null || ! docker info >/dev/null 2>&1; then
    blocked "docker unavailable"
fi

work="$(mktemp -d)" || blocked "could not create a temporary directory"
trap 'rm -rf "$work"' EXIT
if [[ "${1:-}" == "--worktree" ]]; then
    # Override tar's list parsing for NUL-delimited paths, including leading dashes.
    (cd "$REPO_ROOT" && git ls-files -co --exclude-standard --deduplicate -z \
        | while IFS= read -r -d '' path; do
            if [[ -e "$path" || -L "$path" ]]; then
                printf '%s\0' "$path"
            fi
        done | tar -cf "$work/src.tar" --null -T -) \
        || blocked "could not pack the worktree"
else
    git -C "$REPO_ROOT" archive --format=tar -o "$work/src.tar" HEAD \
        || blocked "git archive HEAD failed"
fi
if ! cp "$SCRIPT_DIR/idempotence-gate.sh" "$work/gate.sh" \
    || ! cp "$SCRIPT_DIR/idempotence_compare.py" "$work/idempotence_compare.py" \
    || ! mkdir -p "$CACHE/uv" "$(dirname "$LOG")"; then
    blocked "could not prepare the gate files"
fi

echo "idempotence gate: $IMAGE, log $LOG" >&2
docker run --rm -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    -v "$work:/gate" -v "$CACHE/uv:/root/.cache/uv" "$IMAGE" \
    bash /gate/gate.sh --inside > "$LOG" 2>&1
drc=$?

if (( drc != 0 )) || [[ ! -f "$work/seconds" || ! -f "$work/differences" ]]; then
    blocked "container did not complete the gate (exit $drc, see $LOG)"
fi
if [[ -s "$work/run-2/claude-calls.log" ]]; then
    printf 'Run 2 Claude shim calls:\n'
    cat "$work/run-2/claude-calls.log"
fi
mapfile -t differences < "$work/differences"
if (( ${#differences[@]} == 0 )); then
    echo "GATE: pass ($(cat "$work/seconds") s)"
    exit 0
fi
cat "$work/comparison" >&2
printf '    %s\n' "${differences[@]}" >&2
echo "GATE: fail — ${#differences[@]} difference(s)"
exit 1
