#!/usr/bin/env bash
# Drop upstream claude-guardrails' inline "git push main" rule when push-guard.sh is on duty.
#
# full/settings.json ships a regex over the raw command text, so it also blocks commands that
# only mention a push to main. hooks/discipline/push-guard.sh parses the command and replaces
# it. install-guardrails.sh merges the upstream template after install-reliability.sh has wired
# push-guard.sh, so a fresh home ended up with both (q137). It calls this after every merge.
#
# The inline rule goes only if a wired push-guard.sh command really blocks a push to main when
# run. Missing, broken or switched off: the inline rule stays. Idempotent; atomic write + backup.
#
# Usage: fix-guardrails-push.sh [--check]     (--check: exit 1 if the rule could be dropped)
set -euo pipefail
SETTINGS="${HOME}/.claude/settings.json"
MODE="${1:-fix}"
[[ $# -le 1 && ( "$MODE" == fix || "$MODE" == --check ) ]] || { echo "usage: $0 [--check]" >&2; exit 2; }
[[ -f "$SETTINGS" ]] || { echo "    OK  no settings.json — nothing to repair"; exit 0; }

python3 - "$SETTINGS" "$MODE" <<'PYEOF'
import json, os, re, shutil, subprocess, sys, tempfile, time
os.umask(0o077)
path, mode = os.path.realpath(sys.argv[1]), sys.argv[2]
MARKER = "Direct push to main/master/production"
PAYLOAD = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push origin main"}})

# The two shapes our installers write (hooks_fail_closed.py adds the off switch in front). Anything else,
# such as an async or conditional hook or a "|| exit 1" tail, might not block, so it doesn't count.
GUARD = re.compile(r"(?:\[ -[ef] [^;&|]+ \] && exit 0; )?bash ~/\.claude/hooks/discipline/push-guard\.sh")
GUARD_KEYS = {"type", "command", "timeout", "onFailure"}

with open(path, "rb") as fh:
    original = fh.read()
config = json.loads(original)
entries = (config.get("hooks") or {}).get("PreToolUse") or []


def inline(hook):
    command = hook.get("command", "")
    return command.startswith("bash -c ") and MARKER in command


def blocks(hook):
    if hook.get("type") != "command" or set(hook) - GUARD_KEYS or not GUARD.fullmatch(hook["command"]):
        return False
    try:
        run = subprocess.run(["/bin/sh", "-c", hook["command"]], input=PAYLOAD, text=True, cwd="/",
                             capture_output=True, timeout=min(hook.get("timeout", 10), 10))
    except subprocess.TimeoutExpired:
        return False
    # 2 means "block", but bash also exits 2 on a syntax error; the guard says BLOCKED.
    return run.returncode == 2 and "BLOCKED" in run.stderr


found = sum(inline(h) for e in entries for h in e.get("hooks", []))
if not found:
    print("    OK  no inline push rule")
    sys.exit(0)
# Only a guard that sees every Bash call can stand in for the inline rule.
guards = [h for e in entries if e.get("matcher") in ("Bash", "*", "", None)
          for h in e.get("hooks", []) if "push-guard.sh" in h.get("command", "")]
if not any(blocks(h) for h in guards):
    print("    OK  inline push rule kept: push-guard.sh isn't wired, or doesn't block when run")
    sys.exit(0)
if mode == "--check":
    print(f"    X   {found} inline push rule(s) duplicate push-guard.sh")
    sys.exit(1)

kept = []
for entry in entries:
    hooks = entry.get("hooks", [])
    rest = [h for h in hooks if not inline(h)]
    if len(rest) != len(hooks):
        if not rest:
            continue
        entry["hooks"] = rest
    kept.append(entry)
config["hooks"]["PreToolUse"] = kept

backup = f"{path}.bak.pushrule.{time.strftime('%Y%m%d-%H%M%S')}"
shutil.copy2(path, backup)
with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), delete=False) as tmp:
    json.dump(config, tmp, indent=2)
    tmp.write("\n")
    tmp.flush()
    os.fsync(tmp.fileno())
shutil.copymode(path, tmp.name)
with open(path, "rb") as fh:
    if fh.read() != original:
        os.unlink(tmp.name)
        sys.exit("    X   settings.json changed meanwhile; nothing written. Run this again.")
os.replace(tmp.name, path)
print(f"    OK  dropped {found} inline push rule(s); push-guard.sh covers them (backup: {backup})")
PYEOF
