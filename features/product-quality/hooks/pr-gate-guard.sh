#!/usr/bin/env bash
# PreToolUse guard: no PR without a current first-run-gate pass.
#
# Fails OPEN by design. A guard that blocks every PR on this machine when it hits
# an unforeseen case is worse than the problem it prevents, so anything the guard
# cannot establish results in an allow-with-warning — never a block.
#
# Blocks only when ALL of these hold:
#   - the tool call runs `gh pr create`, `tea pr create` or `tea pulls create`
#   - the project has a PRODUCT.md (no brief yet = warn, so retrofit is possible)
#   - the diff vs the base branch touches something other than docs/tests
#   - .first-run-gate/report.json is missing, failed, or older than HEAD
#
# Override: PRODUCT_GATE_OVERRIDE=1 as a prefix of the PR command itself
# (`PRODUCT_GATE_OVERRIDE=1 gh pr create`; with several PR commands in one call, of
# each one), or in the hook's environment. Either way it
# is recorded in the message, not silent.
#
# Known limit: a PR opened another way (curl to the Gitea API, `bash -c '...'`, a script,
# command substitution) never reaches this match. The forge gates cover those.
set -uo pipefail

INPUT="$(cat)"

# Match an actual invocation, not a mention. `echo "gh pr create"` or a comment
# about it is not a PR; blocking those trains people to reach for the override.
# The command is split into simple commands the way the shell would: quotes and
# backslashes respected, `#` comments dropped, split on ; & | newline ( ), `<` and `>`
# end a word and the redirection's target is dropped (`gh pr create>out`). Leading
# VAR=value words, `sudo` and `env` are skipped, so `FOO=1 gh pr create` matches.
# Until 2026-12-03 a regex did this: any env prefix skipped the gate, and
# `echo "x; gh pr create"` or `true # ; gh pr create` matched.
# Here-documents (`<<WORD`, `<<-WORD`; not the `<<<` here-string): the body, from the next
# line to a line equal to WORD with quotes removed (leading tabs allowed for `<<-`), is data
# and is skipped; parsing goes on after it. No terminator: the body runs to the end, as in bash.
# Prints `match`, `override` (PRODUCT_GATE_OVERRIDE=1 prefixes every PR command in the
# call: an override covers only its own command) or nothing.
# A command that cannot be parsed (unterminated quote) never fails open: it falls back to
# main's line-by-line regex, VAR=value, sudo and env prefixes allowed, and a hit there is
# `match` (an override written in it is not honoured).
# Known limit: a PR command inside `$(...)` in an unquoted-delimiter here-document body runs
# but is not seen (nor was it before).
# The hook's JSON goes to Python on stdin, never as an argument: a command longer than
# the kernel's single-argument limit (128 KiB) kept Python from starting (fail open).
PARSER="$(cat <<'PY'
import json, re, sys

ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Fallback when the command cannot be parsed: main's regex, line by line, plus env prefixes.
FALLBACK = re.compile(
    r"(^|[;&|])[ \t]*((sudo|env)[ \t]+|[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+)*"
    r"(gh[ \t]+pr|tea[ \t]+(pr|pulls))[ \t]+create\b", re.MULTILINE)


def simple_commands(s):
    cmds, words, word, i, n = [], [], None, 0, len(s)
    # the next word is a redirection's target, not part of the command: True, or for a
    # here-document ("heredoc", strip_tabs), whose word is the body's delimiter
    target = False
    heredocs = []  # (delimiter, strip_tabs) whose bodies start after the next newline

    def end_word():
        nonlocal word, target
        if word is not None:
            if isinstance(target, tuple):
                heredocs.append(("".join(word), target[1]))
            if target:
                target = False
            else:
                words.append("".join(word))
            word = None

    def end_cmd():
        nonlocal words, target
        end_word()
        target = False
        if words:
            cmds.append(words)
            words = []

    while i < n:
        c = s[i]
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ValueError("unterminated '")
            word = (word or []) + list(s[i + 1:j])
            i = j + 1
        elif c == '"':
            buf, i = [], i + 1
            while True:
                if i >= n:
                    raise ValueError('unterminated "')
                ch = s[i]
                if ch == "\\" and i + 1 < n and s[i + 1] in '"\\$`\n':
                    buf.append(s[i + 1])
                    i += 2
                elif ch == '"':
                    i += 1
                    break
                else:
                    buf.append(ch)
                    i += 1
            word = (word or []) + buf
        elif c == "\\":
            if i + 1 < n and s[i + 1] != "\n":
                word = (word or []) + [s[i + 1]]
            i += 2
        elif c == "#" and word is None:
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c in " \t\r":
            end_word()
            i += 1
        elif c in "<>":
            if word is not None and "".join(word).isdigit():  # the fd in 2>err
                word = None
            end_word()
            if s.startswith("<<", i) and not s.startswith("<<<", i):
                i += 2
                strip = s.startswith("-", i)
                i += strip
                target = ("heredoc", strip)
                continue
            i += 1
            while i < n and s[i] in "<>&|":  # >> >& >| <<<
                i += 1
            target = True
        elif c == "\n":
            end_cmd()
            i += 1
            for delim, strip in heredocs:  # skip each body in turn: data, not code
                while i < n:
                    j = s.find("\n", i)
                    j = n if j < 0 else j
                    line = s[i:j]
                    i = j + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
            heredocs.clear()
        elif c in ";&|()":
            end_cmd()
            i += 1
        else:
            word = (word or []) + [c]
            i += 1
    end_cmd()
    return cmds


def is_pr_create(words):
    return (words[:3] == ["gh", "pr", "create"]
            or (len(words) >= 3 and words[0] == "tea" and words[1] in ("pr", "pulls")
                and words[2] == "create"))


try:
    command = json.load(sys.stdin)["tool_input"]["command"]
except (ValueError, KeyError, TypeError):
    raise SystemExit
try:
    commands = simple_commands(command)
except (ValueError, TypeError):
    if isinstance(command, str) and FALLBACK.search(command):
        print("match")
    raise SystemExit
overrides = []  # one per PR command: does PRODUCT_GATE_OVERRIDE=1 prefix it?
for words in commands:
    env, k = {}, 0
    while k < len(words):
        if ASSIGN.match(words[k]):
            name, _, value = words[k].partition("=")
            env[name] = value
        elif words[k] not in ("sudo", "env"):
            break
        k += 1
    if is_pr_create(words[k:]):
        overrides.append(env.get("PRODUCT_GATE_OVERRIDE") == "1")
if overrides:
    print("override" if all(overrides) else "match")
PY
)"
verdict="$(printf '%s' "$INPUT" | python3 -c "$PARSER" 2>/dev/null)"
[ -n "$verdict" ] || exit 0

allow_with_note() { printf '%s\n' "product-quality: $*" >&2; exit 0; }
block() {
  printf '%s\n' "BLOCKED by product-quality gate: $*" >&2
  printf '%s\n' "Run: python3 \$STACK_ROOT/features/product-quality/first_run_gate.py ." >&2
  printf '%s\n' "Override (recorded): PRODUCT_GATE_OVERRIDE=1 gh pr create ..." >&2
  exit 2
}

if [ "$verdict" = "override" ]; then
  allow_with_note "override in effect (PRODUCT_GATE_OVERRIDE=1 in the command) — PR created without a gate pass"
fi
if [ "${PRODUCT_GATE_OVERRIDE:-0}" = "1" ]; then
  allow_with_note "override in effect (PRODUCT_GATE_OVERRIDE=1 in the hook environment) — PR created without a gate pass"
fi

repo_root="$(git rev-parse --show-toplevel 2>/dev/null)" || allow_with_note "not a git repo — gate skipped"
[ -n "$repo_root" ] || allow_with_note "not a git repo — gate skipped"
[ -f "$repo_root/PRODUCT.md" ] || allow_with_note "no PRODUCT.md yet — gate skipped (write one with the product-brief skill)"

base="$(git -C "$repo_root" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || echo origin/main)"
changed="$(git -C "$repo_root" diff --name-only "$base"...HEAD 2>/dev/null)" || allow_with_note "cannot diff against $base — gate skipped"
[ -n "$changed" ] || allow_with_note "no changes against $base — gate skipped"

runtime_change=0
while IFS= read -r file; do
  [ -n "$file" ] || continue
  case "$file" in
    docs/*|*.md|test/*|tests/*|*_test.py|*_test.go|*.test.ts) ;;
    *) runtime_change=1; break ;;
  esac
done <<< "$changed"

[ "$runtime_change" = "1" ] || allow_with_note "docs/tests only — gate skipped"

report="$repo_root/.first-run-gate/report.json"
[ -f "$report" ] || block "no gate report found"

python3 - "$report" "$(git -C "$repo_root" rev-parse HEAD)" <<'PY' || exit $?
import json, sys
report_path, head = sys.argv[1], sys.argv[2]
try:
    with open(report_path) as fh:
        report = json.load(fh)
except Exception as exc:
    print(f"BLOCKED by product-quality gate: report unreadable ({exc})", file=sys.stderr)
    raise SystemExit(2)
state = report.get("state")
if state != "pass":
    print(f"BLOCKED by product-quality gate: last run was {state!r}", file=sys.stderr)
    for failure in report.get("failures", []):
        print(f"  - {failure.get('kind')}: {failure.get('detail')}", file=sys.stderr)
    raise SystemExit(2)
if report.get("git_head") != head:
    print("BLOCKED by product-quality gate: report is for an older commit — re-run it",
          file=sys.stderr)
    raise SystemExit(2)
PY
exit 0
