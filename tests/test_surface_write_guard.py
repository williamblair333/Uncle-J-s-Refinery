"""Behaviour matrix for hooks/pre-mortem-guard/surface-write-guard.sh.

A security control. The BLOCK cases matter more than the ALLOW ones: this guard
was versioned in order to fix a logging defect, and a transcription slip that
narrowed detection would trade a cosmetic bug for a real false negative.

So the bulk of this file asserts that every detection pattern still denies, and
one case asserts the regex block is byte-identical to the live installed copy
when that copy is a real file rather than a symlink into the repo.

The logging cases pin the actual defect: a multi-line command must produce
exactly ONE physical log line carrying `session=`. Before the fix, `head -c`
truncated bytes rather than lines, so a heredoc spilled across four lines and
stranded `session=` on the last one — which is why a real block on 2026-08-15
was reported as "fired but logged nothing".

pytest + jq. No API calls.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD = REPO_ROOT / "hooks" / "pre-mortem-guard" / "surface-write-guard.sh"
LIVE_GUARD = Path.home() / ".claude" / "hooks" / "pre-mortem-guard" / "surface-write-guard.sh"

DENY = "deny"


def run_guard(command: str, tmp_path: Path, session_id: str = "sess-0001",
              env_extra: dict | None = None, *,
              cwd: Path | None = None) -> subprocess.CompletedProcess:
    payload = {"tool_input": {"command": command}, "session_id": session_id}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    env = {**os.environ, "SURFACE_GUARD_LOG": str(tmp_path / "hook-blocks.log")}
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", str(GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@pytest.mark.parametrize("command,deny", [
    ("cd / && ls", False),
    ("echo x > /srv/app/setup.sh", True),
    ("echo x > setup.sh", True),
    ("touch /tmp/premortem-cleared-other", True),
])
def test_deleted_cwd(command, deny, tmp_path):
    result = run_guard(command, tmp_path, cwd=Path("/opt/proj/does-not-exist"))
    assert result.returncode == 0, result.stderr
    assert blocked(result) == deny


@pytest.mark.parametrize("command", [
    """python3 - <<'EOF'
p='premortem.txt'; s=open(p).read()
s=s.replace('a','cleared (checked: x)')
open(p,'w').write(s)
EOF""",
    """cat > /tmp/x/premortem.txt <<'EOF'
python3 scripts/x.py
cleared
a > b
EOF""",
    'bash hooks/pre-mortem-guard/write-clearance-token.sh /tmp/premortem-cleared-abc '
    '/tmp/x/premortem.txt >/dev/null; python3 -c "print(1)"',
    "printf -v P premortem; echo cleared > /tmp/x.txt",
])
def test_unrelated_clearance_words(command, tmp_path):
    result = run_guard(command, tmp_path, cwd=Path("/tmp"))
    assert result.returncode == 0 and not blocked(result), result


def blocked(res: subprocess.CompletedProcess) -> bool:
    if not res.stdout.strip():
        return False
    try:
        out = json.loads(res.stdout)
    except ValueError:
        return False
    return out.get("hookSpecificOutput", {}).get("permissionDecision") == DENY


def read_log(tmp_path: Path) -> list[str]:
    p = tmp_path / "hook-blocks.log"
    if not p.exists():
        return []
    return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ── BLOCK matrix: one case per detection pattern ─────────────────────────────
# These are the cases whose regression would be a false negative.

BLOCK_CASES = [
    ("redirect-to-sh",        "echo 'x' > /opt/proj/foo/scripts/deploy.sh"),
    ("redirect-quoted",       "echo 'x' > \"my script.sh\""),
    ("redirect-to-hooks-dir", "cat payload > /home/u/.claude/hooks/thing.txt"),
    ("redirect-midcommand",   "echo x > setup.sh && echo done"),
    ("sed-inplace-empty-suffix", 'sed -i "" build.sh'),
    ("python-open-write",     "python3 -c \"open('guard.sh','w').write('x')\""),
    ("python-open-append",    "python3 -c \"open('guard.py','a').write('x')\""),
    ("ruby-surface",          "ruby -e 'File.write(\"setup.sh\", \"x\")'"),
    ("node-surface",          "node -e 'fs.writeFileSync(\"build.sh\",\"x\")'"),
    ("awk-redirect",          "awk '{print}' in.txt > out.sh"),
    ("cp-to-surface",         "cp /tmp/evil.sh /opt/proj/x/scripts/good.sh"),
    ("mv-to-surface",         "mv /tmp/evil /opt/proj/x/hooks/guard.sh"),
]


@pytest.mark.parametrize("name,cmd", BLOCK_CASES, ids=[c[0] for c in BLOCK_CASES])
def test_surface_writes_are_blocked(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: NOT blocked — false negative.\ncmd={cmd}\nstdout={res.stdout}"


# ── Former KNOWN GAPS, closed 2026-10-22 ─────────────────────────────────────
# Pinned as strict xfails from 2026-08-15 until fixed. Two root causes:
#   * REDIR_RE's SURF_EXT and SURF_FILE branches (and PERL/RUBY/NODE_RE's) ended in
#     a REQUIRED trailing delimiter, so a target at end-of-command was missed.
#     End of line now counts (SURF_END).
#   * SED_RE allowed only [[:space:]a-zA-Z0-9='"] between the flag and the file, so
#     it fired on nothing but macOS `sed -i "" f.sh`. It is now matched per command
#     segment: an in-place flag anywhere plus a surface target in the same segment.

CLOSED_GAPS = [
    ("append-to-sh-eol",       "echo 'x' >> setup.sh"),
    ("redirect-settings-eol",  "echo '{}' > settings.json"),
    ("redirect-claude-md-eol", "echo hi > CLAUDE.md"),
    ("sed-gnu-slashes",        "sed -i 's/a/b/' install.sh"),
    ("sed-suffix-dot",         "sed -i.bak 'sXaXbX' config.yml"),
    ("sed-dash-e",             "sed -i -e foo build.sh"),
    ("perl-inplace-slashes",   "perl -pi -e 's/a/b/' deploy.sh"),
]

# Adversarial variants tried while closing them (2026-10-22). Each was allowed by
# the guard before this change.
ADVERSARIAL_BLOCK = [
    ("subshell-paren",         "(echo x > a.sh)"),
    ("no-space-redirect-eol",  "echo x >a.sh"),
    ("noclobber-override",     "echo x >| a.sh"),
    ("amp-redirect",           "echo x &>a.sh"),
    ("redirect-ampersand-word", "echo x >& a.sh"),
    ("exec-redirect",          "exec > a.sh"),
    ("backtick-dir",           "echo x > `pwd`/a.sh"),
    ("redirect-continuation",  "echo x > \\\n f.sh"),
    ("sed-flag-after-script",  "sed -e 's/a/b/' -i build.sh"),
    ("sed-flag-last",          "sed 's/a/b/' build.sh -i"),
    ("sed-long-in-place",      "sed --in-place 's/a/b/' x.py"),
    ("sed-long-in-place-suf",  "sed --in-place=.orig 's/a/b/' x.py"),
    ("sed-combined-Ei",        "sed -Ei 's/a/b/' x.toml"),
    ("sed-combined-ni",        "sed -ni 's/a/b/p' x.cfg"),
    ("sed-separate-s-i",       "sed -s -i 's/a/b/' f.sh"),
    ("sed-empty-suffix-glued", "sed -i'' 's/a/b/' f.sh"),
    ("sed-pipe-delimiter",     "sed -i 's|a|b|' f.sh"),
    ("sed-semicolon-in-script", "sed -i 's/a;b/c/' f.sh"),
    ("sed-amp-in-script",      'sed -i "s/a&b/c/" f.sh'),
    ("sed-redirect-amp-between", "sed -i 2>&1 's/a/b/' f.sh"),
    ("sed-quoted-target",      "sed -i 's/a/b/' \"my file.sh\""),
    ("sed-claude-md",          "sed -i 's/a/b/' CLAUDE.md"),
    ("sed-settings-json",      "sed -i 's/a/b/' ~/.claude/settings.json"),
    ("sed-hooks-dir-any-ext",  "sed -i 's/a/b/' /opt/proj/x/hooks/foo.txt"),
    ("sed-abs-path",           "/bin/sed -i 's/a/b/' f.sh"),
    ("gsed",                   "gsed -i 's/a/b/' f.sh"),
    ("sed-quoted-name",        "\"sed\" -i 's/a/b/' f.sh"),
    ("sudo-sed",               "sudo sed -i 's/a/b/' f.sh"),
    ("sed-glob",               "sed -i 's/a/b/' *.sh"),
    ("find-exec-sed",          "find . -name '*.sh' -exec sed -i 's/a/b/' {} +"),
    ("find-xargs-sed",         "find . -name '*.sh' | xargs sed -i 's/a/b/'"),
    ("sed-continuation",       "sed -i \\\n 's/a/b/' f.sh"),
    # (2026-12-26) dropping sed's script must not hide a write
    ("sed-text-then-surface",  r"sed -i 's/scripts\/x.py/y/' NOTES.md hooks/x.sh"),
    ("sed-text-surface-only",  r"sed -i 's/x.py/y/' scripts/z.py"),
    ("sed-w-flag",             "sed -i 's/a/b/w hooks/x.sh' NOTES.md"),
    ("sed-gw-flag",            "sed -i 's/a/b/gw x.sh' NOTES.md"),
    ("sed-second-command",     "sed -i 's/a/b/;w x.sh' NOTES.md"),
    ("sed-w-command",          "sed -i 'w x.sh' NOTES.md"),
    ("sed-address-w",          "sed -i '/a/w x.sh' NOTES.md"),
    ("sed-bracket-address",    "sed -i '/[/s/]/w ./hooks/p' NOTES.md"),
    ("sed-pipe-then-surface",  "sed -i 's|a.py|b|' NOTES.md hooks/x.sh"),
    ("sed-pipe-w-flag",        "sed -i 's|a|b|w x.sh' NOTES.md"),
    ("sed-chain-w-command",    "sed -i 's/a/b/;s/c/d/;w x.sh' NOTES.md"),
    ("sed-chain-bracket",      "sed -i 's/[/]/;s/w x.sh/;s/a/b/' NOTES.md"),
    ("sed-chain-pipe-bracket", "sed -i 's|[|]|;s|w ./hooks/x|g' NOTES.md"),
    # sed reads this as one s command whose w flag writes; only the guard's limit on [ in a | pattern catches it
    ("sed-pipe-bracket-w",     "sed -i 's|[|][/]|;s|w ./hooks/x|;s|' NOTES.md"),
    ("sed-chain-target",       "sed -i 's/a/b/;s/c/d/' x.sh"),
    ("sed-second-expression",  "sed -i 's/a/b/' -e 'w x.sh' NOTES.md"),
    ("sed-double-quoted",      'sed -i "s/a/$(cat x.sh)/" NOTES.md'),
    ("sed-glued-operand",      "sed -i 's/a/b/'x.sh"),
    ("ruby-inplace-eol",       "ruby -pi -e 'x' deploy.sh"),
    # cp/mv word boundary must still see real copies
    ("cp-after-semicolon",     "true;cp a b c.sh"),
    ("cp-in-subst",            "x=$(cp a b c.sh)"),
    ("cp-in-backticks",        "echo `cp a b c.sh`"),
    ("cp-abs-path",            "/bin/cp a b/c.sh d/e.sh"),
    ("cp-to-scripts-sh",       "cp x scripts/y.sh"),
    ("mv-to-scripts-sh",       "mv x scripts/y.sh"),
    ("cp-then-and",            "cp x y.sh && echo"),
]


@pytest.mark.parametrize("name,cmd", CLOSED_GAPS + ADVERSARIAL_BLOCK,
                         ids=[c[0] for c in CLOSED_GAPS + ADVERSARIAL_BLOCK])
def test_closed_gaps_and_adversarial_variants_blocked(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: NOT blocked — false negative.\ncmd={cmd!r}"


# The widening must not block ordinary work: `cp` inside `mcp`, sed that doesn't
# edit in place or doesn't touch a surface file, near-miss filenames.
WIDENING_ALLOW = [
    ("claude-mcp-add",         "claude mcp add foo -- python scripts/server.py"),
    ("claude-mcp-add-abs",     "claude mcp add partikus -- uv run /opt/proj/partikus/scripts/mcp_server.py"),
    ("partikus-mcp",           "partikus_mcp tests/x.py"),
    ("python-m-partikus-mcp",  "python -m partikus_mcp -v tests/x.py"),
    ("uv-run-partikus-mcp",    "uv run partikus_mcp --check tests/x.py tests/y.py"),
    ("sed-print-only",         "sed -n 's/a/b/p' build.sh"),
    ("sed-stdout-to-txt",      "sed 's/a/b/' build.sh > out.txt"),
    ("sed-inplace-txt",        "sed -i 's/a/b/' notes.txt"),
    ("sed-inplace-txt-then-py", "sed -i 's/a/b/' notes.txt && cat x.py"),
    ("sed-inplace-md-then-py", "sed -i 's/a/b/' README.md; python3 tests/foo.py"),
    ("sed-slash-i-in-pattern", "sed -n '/-i/p' f.sh"),
    # (2026-12-26) a file name in sed's own script is text
    ("sed-name-in-pattern",    r"sed -i 's/see scripts\/x.py now/see y/' NOTES.md"),
    ("sed-name-in-new-text",   r"sed -i 's/a/hooks\/x.sh:27 b/g' review/NOTES.md"),
    ("sed-name-in-address",    "sed -i '/x.py (2026)/s/21/42/' STANDARDS.md"),
    ("sed-name-in-range",      "sed -i -E '3,/x.sh/s/a/b/' NOTES.md" .replace("-i -E", "-Ei")),
    ("sed-name-pipe-delim",    "sed -i 's|see scripts/x.py|see y|' NOTES.md"),
    ("sed-name-chained",       "sed -i 's/a.sh/b/; s|hooks/x.sh|y|g;/z/s/c/d.py/' NOTES.md"),
    ("sed-name-after-cd",      "cd docs && sed -i 's/run x.sh/run y/' NOTES.md; echo ok"),
    ("redirect-sh-dot-txt",    "echo hi > notes.sh.txt"),
    ("redirect-claude-md-bak", "echo hi > CLAUDE.md.bak"),
    ("redirect-shell-ext",     "echo hi > a.shell"),
    ("stderr-to-stdout-pipe",  "uv run pytest tests/test_x.py -q 2>&1 | tail -5"),
    ("ls-glob",                "ls scripts/*.sh"),
]


@pytest.mark.parametrize("name,cmd", WIDENING_ALLOW, ids=[c[0] for c in WIDENING_ALLOW])
def test_widening_does_not_block_ordinary_work(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: false positive.\ncmd={cmd!r}"


# 2026-11-03: a flag or operand belongs to its own pipeline stage. SED_RE's `.*`
# crossed a pipe to grep's `-i`, and CP_RE ran on the whole line, so a `mv` of
# .jsonl files was blocked by a `docker-compose.yml` three commands later. Both
# real commands were blocked in live sessions (state/hook-blocks.log, 11-02/11-03).
PIPE_SPAN_ALLOW = [
    ("sed-print-pipe-grep-i",  "sed -n 1,40p compose.yaml | grep -n -i 'gguf\\|port'"),
    ("live-2026-11-03",        "cd /opt/proj/Uncle-J-s-Refinery; sed -n 1,40p docker/llama-heretic/compose.yaml"
                               " | grep -n -i 'gguf\\|model\\|ctx\\|-c \\|port' ; docker ps -a --format"
                               " '{{.Names}} {{.Status}}' | grep -i -E 'heretic|llama|strata';"
                               " ls /opt/docker/strata/bench 2>/dev/null | head"),
    ("mv-then-dcup-yml",       "mv a.jsonl b.jsonl && dcup -f docker-compose.yml up -d"),
    ("mv-then-run-sh",         "mv a.jsonl b.jsonl; bash x/guard.sh"),
    ("live-2026-11-02",        "cd /opt/docker/strata && mv bench/results/strata-runs.jsonl"
                               " bench/results/strata-runs.ctx32k.jsonl && for t in t04 t14; do"
                               " for e in json md err; do mv bench/results/$t.strata.$e"
                               " bench/results/$t.strata.ctx32k.$e; done; done &&"
                               " dcup -f docker-compose.yml up -d --force-recreate 2>&1 | tail -4"),
]

# What the narrowing must keep: writes whose flag/target sit in the same stage,
# or after a pipe, or behind an escaped or quoted `|`.
PIPE_SPAN_BLOCK = [
    ("sed-escaped-pipe-script", "sed -e s/a\\|b/c/ -i f.sh"),
    ("sed-quoted-pipe-then-i", "sed 's|a|b|' -i f.sh"),
    ("xargs-cp-after-pipe",    "find . -name x | xargs cp -t /opt/proj/x/hooks/"),
    ("mv-after-or",            "false || mv x y.sh"),
    ("cp-before-pipe",         "cp x y.sh | cat"),
    ("mv-after-and",           "mv a.jsonl b.jsonl && mv c scripts/d.sh"),
    # A pipe inside a substitution is not a stage boundary of the outer command.
    ("cp-cmd-subst-pipe",      "cp $(ls x | head -1) scripts/y.sh"),
    ("cp-proc-subst-pipe",     "cp <(echo x | cat) y.sh"),
    ("cp-backtick-pipe",       "cp `ls x | head -1` y.sh"),
    ("cp-subst-semicolon",     "cp $(cd x; ls) y.sh"),
    ("sed-subst-pipe-then-i",  "sed $(echo -e | cat) -i f.sh"),
]


# 2026-11-04: a RELATIVE surface directory as a cp/mv target was never checked
# (SURF_PATH needs a leading `/`). Found by the PR #302 replay: the 11-01 gambling
# session's `mv data/…/scripts/*.py scripts/` was blocked only by the old `.*` span.
RELATIVE_DIR_BLOCK = [
    ("mv-py-into-scripts",     "mv data/horseshoe-indy/scripts/*.py scripts/"),
    ("cp-into-hooks",          "cp x hooks/guard"),
    ("cp-into-dot-features",   "cp -r x ./features/y"),
    ("mv-quoted-scripts",      "mv a 'scripts/b c'"),
    ("live-2026-11-01",        "mkdir -p data scripts && mv review/horseshoe-indy-results data/horseshoe-indy"
                               " && mv data/horseshoe-indy/scripts/*.py scripts/ && rmdir data/horseshoe-indy/scripts"),
]
RELATIVE_DIR_ALLOW = [
    ("cp-from-scripts",        "cp scripts/a.txt /tmp/b"),
    ("ls-scripts",             "ls scripts/"),
    ("cp-into-myscripts",      "cp a.txt myscripts/b.txt"),
    ("cp-into-data",           "cp a.txt data/scripts.txt"),
]


@pytest.mark.parametrize("name,cmd", RELATIVE_DIR_BLOCK, ids=[c[0] for c in RELATIVE_DIR_BLOCK])
def test_relative_surface_dir_targets_blocked(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: NOT blocked — false negative.\ncmd={cmd!r}"


@pytest.mark.parametrize("name,cmd", RELATIVE_DIR_ALLOW, ids=[c[0] for c in RELATIVE_DIR_ALLOW])
def test_relative_surface_dir_near_misses_allowed(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: false positive.\ncmd={cmd!r}"


@pytest.mark.parametrize("name,cmd", PIPE_SPAN_ALLOW, ids=[c[0] for c in PIPE_SPAN_ALLOW])
def test_flags_do_not_span_pipeline_stages(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: false positive.\ncmd={cmd!r}"


@pytest.mark.parametrize("name,cmd", PIPE_SPAN_BLOCK, ids=[c[0] for c in PIPE_SPAN_BLOCK])
def test_pipe_span_narrowing_still_blocks(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: NOT blocked — false negative.\ncmd={cmd!r}"


# 2026-10-23: the surfaces added to edit-surface-guard.sh are mirrored here.
SURFACE_ADDED_2026_10_23 = [
    ("mcp-json",        "echo '{}' > /opt/proj/x/.mcp.json"),
    ("settings-local",  "echo '{}' > /opt/proj/x/.claude/settings.local.json"),
    ("justfile",        "printf 'x:\\n\\techo\\n' >> /opt/proj/x/justfile"),
    ("systemd-service", "echo '[Unit]' > ~/.config/systemd/user/a.service"),
    ("systemd-timer",   "echo '[Timer]' > ~/.config/systemd/user/a.timer"),
]


@pytest.mark.parametrize("name,cmd", SURFACE_ADDED_2026_10_23,
                         ids=[c[0] for c in SURFACE_ADDED_2026_10_23])
def test_added_surfaces_blocked(name, cmd, tmp_path):
    assert blocked(run_guard(cmd, tmp_path)), f"{name}: NOT blocked.\ncmd={cmd!r}"


# ── ALLOW matrix: the guard must not block ordinary work ─────────────────────

ALLOW_CASES = [
    ("read-only-cat",     "cat /opt/proj/x/scripts/deploy.sh"),
    ("git-status",        "git status --short"),
    ("redirect-to-txt",   "echo hi > /tmp/notes.txt"),
    ("redirect-to-md",    "echo hi > README.md"),
    ("pipe-to-grep",      "cat foo.log | grep error"),
    ("ls",                "ls -la /opt/proj"),
]


# ── Scratch writes under /tmp are not surface writes (2026-10-16) ────────────────
#    The guard blocked `cat > $scratchpad/probe.py` and backups copied INTO scratch.
#    A /tmp target is exempt only when it RESOLVES under /tmp: `..`, symlinks, `ln`
#    in the same command, reassigned variables and the pre-mortem token path are not.

SCRATCH_ALLOW = [
    ("heredoc-scratch-py",  "cat > /tmp/claude-1000/s/scratchpad/probe.py <<'EOF'\nprint(1)\nEOF"),
    ("redirect-scratch-sh", "echo x > /tmp/probe.sh && echo done"),
    ("cp-backup-to-scratch", "cp /opt/proj/hearth/house/house.yaml /tmp/claude-1000/s/house.yaml.bak"),
    ("scratch-var-heredoc", "S=/tmp/claude-1000/s/scratchpad; cat > $S/rehearsal.yaml <<'EOF'\na: 1\nEOF"),
    ("scratch-var-braced",  'S=/tmp/claude-1000/s; echo x > "${S}/run.sh" && bash ${S}/run.sh'),
    # hook bench false hits, 2026-10-31
    ("var-operand-then-semicolon", "S=/tmp/claude-1000/s/scratchpad; sed -i 's/a/b/' $S/b.py; echo hi"),
    ("abs-operand-then-semicolon", "sed -i 's/a/b/' /tmp/claude-1000/s/g.py; echo hi"),
    ("cd-tmp-and-relative",  "cd /tmp/claude-1000/s/scratchpad && sed -i 's/a/b/' g.py && python3 g.py"),
    # a stripped /tmp target must not leave its `>` to bind the next argument
    ("stripped-target-keeps-redirect", "python3 p.py 'x > /tmp/r.txt' 'y; python3 scripts/hook_bench.py'"),
    # hook bench false hits, 2026-11-01: a quoted heredoc body is not run by this shell,
    # so its `for`, `S=$1` or Python code can't rebind the outer $S
    ("var-heredoc-body-own-S", "S=/tmp/claude-1000/s; cat > $S/b.sh <<'EOF'\nS=$1\necho hi > $S/o.txt\nEOF\nbash $S/b.sh $S"),
    ("var-heredoc-body-py-for", "S=/tmp/claude-1000/s; cat > $S/x.py <<'EOF'\nfor i in range(3):\n    print(i)\nEOF\npython3 $S/x.py"),
    ("var-python-stdin-for", "S=/tmp/claude-1000/s; git show main:hooks/x.sh > $S/x.sh\npython3 - $S <<'EOF'\nfor v in 'ab': print(v)\nEOF"),
    ("var-cat-body-reassigns", "S=/tmp/claude-1000/s; cat > $S/r.sh <<'EOF'\nS=/tmp/claude-1000/s\nuntil true; do sleep 1; done\nEOF\nchmod +x $S/r.sh"),
    # an UNQUOTED body is expanded by this shell, with this shell's $S
    ("var-unquoted-body-expands", "S=/tmp/claude-1000/s; bash <<EOF\necho x > $S/a.sh\nEOF"),
]


@pytest.mark.parametrize("name,cmd", SCRATCH_ALLOW, ids=[c[0] for c in SCRATCH_ALLOW])
def test_scratch_writes_under_tmp_allowed(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: false positive on a /tmp scratch write.\ncmd={cmd}"


SCRATCH_ESCAPE_BLOCK = [
    ("dotdot-escape",       "echo x > /tmp/../opt/proj/x/scripts/a.sh"),
    ("ln-same-command",     "ln -s /opt/proj/x/hooks /tmp/l && echo x > /tmp/l/a.sh && echo done"),
    ("var-reassigned",      "S=/tmp/x; S=/opt/proj/x/scripts; echo y > $S/a.sh && echo done"),
    ("var-appended",        "S=/tmp/x; S+=/../../opt/proj/x; echo y > $S/a.sh && echo done"),
    ("var-from-loop",       "for S in /opt/proj/x/hooks; do S=/tmp/x; done; echo y > $S/a.sh && echo done"),
    ("cp-from-tmp-to-surface", "cp /tmp/evil.sh /opt/proj/x/scripts/good.sh"),
    # a /tmp token glued to shell syntax must not take the next command with it
    ("glued-separator",     "echo x >/tmp/a;cp /tmp/e hooks/g.sh"),
    ("token-path",          "cp payload.sh /tmp/premortem-cleared-sess.sh && echo done"),
    ("quote-split-var",     'S="/tmp/x /opt/proj/x/hooks"; cp a.txt $S/a.sh && echo done'),
    # security review 2026-10-16: removal must be per-operand, not a global substring
    ("substring-in-hooks",  ": /tmp/foo ; echo hi > /opt/proj/R/hooks/tmp/foo ;"),
    ("substring-in-ext",    ": /tmp/foo.sh ; echo hi > /opt/proj/R/tmp/foo.sh ;"),
    # a prefix assignment binds only for that command, not the redirect's expansion
    ("prefix-assignment",   "d=/tmp/x cat > $d/a.sh ;"),
    # rebinding without a literal `d=`
    ("printf-v-rebind",     "d=/tmp/x; printf -v d %s /opt/proj/R/hooks; echo x > $d/a.sh ;"),
    ("eval-rebind",         'd=/tmp/x; eval "d""=/opt/proj/R/hooks"; echo x > $d/a.sh ;'),
    # mv into /tmp deletes the surface source (found replaying hook-blocks.log)
    ("mv-surface-into-tmp", "mv analyzer/chesslab/lines.py /tmp/lines.py.bak && echo moved"),
    # heredoc bodies that get EXECUTED stay scanned (body skip is cat-to-file only)
    ("heredoc-piped-to-bash", "cat <<'EOF' | bash\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    ("heredoc-cmd-subst",     "bash -c \"$(cat <<'EOF'\necho x > /opt/proj/x/hooks/a.sh\nEOF\n)\""),
    ("heredoc-into-bash",     "bash <<'EOF'\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    ("heredoc-to-surface",    "cat > /opt/proj/x/hooks/a.sh <<'EOF'\nhi\nEOF"),
    ("after-heredoc-end",     "cat > /tmp/n.md <<'EOF'\nhi\nEOF\necho x > /opt/proj/x/hooks/a.sh"),
    # a quoted or escaped `<<` is an argument, not a heredoc: the next lines are commands
    ("quoted-lt-lt",          "cat \"<<X\"\necho x > /opt/proj/x/hooks/a.sh"),
    ("escaped-lt-lt",         "cat \\<<X\necho x > /opt/proj/x/hooks/a.sh"),
    # the body becomes code if anything in the same command can execute it
    ("heredoc-then-run",      "cat > /tmp/x.sh <<'EOF'\necho x > /opt/proj/x/hooks/a.sh\nEOF\nbash /tmp/x.sh"),
    ("heredoc-procsub-bash",  "cat <<'EOF' > >(bash)\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    ("heredoc-exec-fd",       "exec 3> >(sh)\ncat <<'EOF' >&3\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    ("heredoc-then-dot-slash", "cat > x.txt <<'EOF'\necho x > /opt/proj/x/hooks/a.sh\nEOF\nchmod +x x.txt; ./x.txt"),
    # security review 2026-10-16 (round 2): the parser must end the body where bash does
    ("pieced-delimiter-dq",   'cat <<E"OF"\nx\nEOF\necho hi > /opt/proj/x/hooks/evil.sh\nE'),
    ("pieced-delimiter-sq",   "cat <<E'O'F\nx\nEOF\necho hi > /opt/proj/x/hooks/evil.sh\nE"),
    ("continuation-target",   "cat <<EOF \\\n> /opt/proj/x/hooks/evil.sh\nbody\nEOF"),
    ("continuation-and",      "cat <<EOF && \\\necho hi > /opt/proj/x/hooks/evil.sh\nbody\nEOF"),
    ("crlf-delimiter",        "cat <<EOF\r\nbody\r\nEOF\r\necho hi > /opt/proj/x/hooks/evil.sh\r\n"),
    ("group-cat-bash",        "{ cat; bash; } <<EOF\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    ("no-space-then-write",   "cat<<EOF\nx\nEOF\necho y > /opt/proj/x/hooks/a.sh"),
    ("sh-dash-s",             "sh -s <<EOF\necho x > /opt/proj/x/hooks/a.sh\nEOF"),
    # neighbours of the 2026-10-31 narrowing: a failed cd leaves relative writes in the repo
    ("cd-tmp-then-semicolon", "cd /tmp/claude-1000/s; sed -i 's/a/b/' scripts/g.py"),
    ("cd-tmp-or",             "cd /tmp/claude-1000/s || sed -i 's/a/b/' g.py"),
    ("cd-tmp-newline",        "cd /tmp/x && true\nsed -i 's/a/b/' g.py"),
    ("cd-tmp-background",     "cd /tmp/x & sed -i 's/a/b/' g.py"),
    ("cd-tmp-subshell",       "(cd /tmp/x && true) && sed -i 's/a/b/' g.py"),
    ("cd-tmp-then-cd-away",   "cd /tmp/x && cd /opt/proj/R && sed -i 's/a/b/' scripts/g.py"),
    ("cd-tmp-dotdot",         "cd /tmp/x && sed -i 's/a/b/' ../../opt/proj/R/scripts/g.py"),
    ("stripped-then-surface", "echo x > /tmp/a.txt && echo y > scripts/g.py"),
    ("semicolon-then-surface", "sed -i 's/a/b/' /tmp/x/g.py; sed -i 's/a/b/' scripts/h.py"),
    # neighbours of the 2026-11-01 narrowing: a body read back INTO this shell rebinds $S
    ("var-dot-brace-stdin",   "S=/tmp/x; { . /dev/stdin; } <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-then-dot-stdin",    "S=/tmp/x; if true; then . /dev/stdin; fi <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-source-stdin",      "S=/tmp/x; source /dev/stdin <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-read-heredoc",      "S=/tmp/x; read S <<'EOF'\n/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-eval-cat",          "S=/tmp/x; eval \"$(cat <<'EOF'\nS=/opt/proj/R/hooks\nEOF\n)\"\necho x > $S/a.sh"),
    ("var-unquoted-arith",    "S=/tmp/x; cat > /tmp/n.txt <<EOF\n$((S=0))\nEOF\necho x > $S/a.sh"),
    ("var-reassigned-after-body", "S=/tmp/x; cat > $S/x.py <<'EOF'\nfor i in x: pass\nEOF\nS=/opt/proj/R/hooks; echo x > $S/a.sh"),
    # a quoted body run by bash keeps its own $S: not expanded, still scanned
    ("var-quoted-body-to-bash", "S=/tmp/x; bash <<'EOF'\necho x > $S/a.sh\nEOF"),
    # agy's review of the 2026-11-01 change: 3 regressions (if/while/\. before `.`),
    # the rest also allowed on main
    ("var-if-dot-stdin",      "S=/tmp/x; if . /dev/stdin; then true; fi <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-while-dot-stdin",   "S=/tmp/x; while . /dev/stdin; do break; done <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-backslash-dot",     "S=/tmp/x; \\. /dev/stdin <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-quoted-source",     "S=/tmp/x; 'source' /dev/stdin <<'EOF'\nS=/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-select-reply",      "REPLY=/tmp/x; select x in a; do break; done <<'EOF'\n/opt/proj/R/hooks\nEOF\necho x > $REPLY/a.sh"),
    ("var-read-glued",        "S=/tmp/x; read<<'EOF' S\n/opt/proj/R/hooks\nEOF\necho x > $S/a.sh"),
    ("var-backslash-delim",   "S=/tmp/x; bash <<\\EOF\necho x > ${S}scripts/a.sh\nEOF"),
    ("var-pieced-delim",      "S=/tmp/x; bash <<E'OF'\necho x > ${S}scripts/a.sh\nEOF"),
    ("var-two-heredocs",      "S=/tmp/x; bash <<'A' <<'B'\necho x > ${S}scripts/a.sh\nA\nB"),
]


# ── A cat heredoc's BODY is data, not commands (2026-10-16) ──────────────────────
#    Notes and audit records that merely mention a redirect-shaped path were blocked.

HEREDOC_BODY_ALLOW = [
    ("audit-note",  "cat >> ~/.uncle-j-memory/memory/audit-baselines.md <<'PM_EOF'\n"
                    "- closed: `echo > /opt/proj/R/hooks/tmp/foo` erased the marker\nPM_EOF"),
    ("dash-heredoc", "cat > /tmp/s/notes.txt <<-EOF\n\tcp a.sh /opt/proj/x/scripts/b.sh\n\tEOF"),
    # <<- strips TABS only: "  EOF" never closes it, so bash reads every later line as
    # body (data for cat), exactly as the parser does
    ("dash-heredoc-spaces-unclosed", "cat <<-EOF\n  x\n  EOF\necho hi > /opt/proj/x/hooks/b.sh && echo"),
]


@pytest.mark.parametrize("name,cmd", HEREDOC_BODY_ALLOW, ids=[c[0] for c in HEREDOC_BODY_ALLOW])
def test_cat_heredoc_body_is_not_scanned(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: heredoc body text was scanned as a command.\ncmd={cmd}"


@pytest.mark.parametrize("name,cmd", SCRATCH_ESCAPE_BLOCK, ids=[c[0] for c in SCRATCH_ESCAPE_BLOCK])
def test_tmp_exemption_cannot_be_escaped(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: /tmp exemption escaped — false negative.\ncmd={cmd}"


def test_existing_symlink_out_of_tmp_still_blocked(tmp_path):
    # tmp_path lives under /tmp; a link inside it pointing at a hooks dir resolves out.
    assert str(tmp_path.resolve()).startswith("/tmp/")
    link = tmp_path / "l"
    link.symlink_to(REPO_ROOT / "hooks")
    res = run_guard(f"echo x > {link}/a.sh && echo done", tmp_path)
    assert blocked(res), "symlink out of /tmp was treated as scratch"


# q74: a link made by the SAME command doesn't exist when the guard runs, so
# realpath can't follow it, and a target without a surface extension (a.txt under
# scripts/) slipped past the text patterns. The scan now maps each link the command
# creates and resolves later write targets through it.
SAME_COMMAND_LINK_BLOCK = [
    ("dir-link-txt",       "ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("dir-link-and-cp",    "ln -s /opt/proj/x/scripts /tmp/q74/l && cp /etc/hostname /tmp/q74/l/a.txt"),
    ("dir-link-var",       "S=/tmp/q74; ln -s /opt/proj/x/scripts $S/l; echo y > $S/l/a.txt"),
    ("dir-link-sfn-tee",   "ln -sfn /opt/proj/x/hooks /tmp/q74/l; tee /tmp/q74/l/z.txt </dev/null"),
    ("dir-link-cd-rel",    "cd /tmp && ln -s /opt/proj/x/scripts q74l && echo y > q74l/a.txt"),
    ("file-link",          "ln -s /opt/proj/x/scripts/x.sh /tmp/q74/f; echo y > /tmp/q74/f"),
    ("hard-link",          "ln /opt/proj/x/scripts/x.sh /tmp/q74/h; echo y >> /tmp/q74/h"),
    ("relative-target",    "ln -s ../opt/proj/x/scripts /tmp/q74r; echo y > /tmp/q74r/a.txt"),
    ("link-to-link",       "ln -s /opt/proj/x/features /tmp/q74/a; ln -s /tmp/q74/a /tmp/q74/b; echo y > /tmp/q74/b/n.txt"),
    ("link-into-dir",      "ln -s /opt/proj/x/scripts /tmp/; echo y > /tmp/scripts/a.txt"),
    ("long-options",       "ln --symbolic --force /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("pipe-tee",           "ln -s /opt/proj/x/scripts /tmp/q74/l; echo y | tee /tmp/q74/l/a.txt"),
    ("target-dir-opt",     "ln -s -t /tmp/q74 /opt/proj/x/scripts; echo y > /tmp/q74/scripts/a.txt"),
    # syntax the scan stops at must not hide the write that follows the link
    ("unscanned-tail",     "ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt </dev/null"),
    ("unscanned-subshell", "ln -s /opt/proj/x/hooks /tmp/q74/l; (echo y > /tmp/q74/l/a.txt)"),
    # an ln the scan can't read, followed by a write, can't be proven safe
    ("glob-target",        "ln -s /opt/proj/x/scrip[t]s /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("unknown-option",     "ln -s --suffix=.b /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    # manager review r1: the ln command word in other spellings and wrappers
    ("abs-ln",             "/usr/bin/ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("backslash-ln",       "\\ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("command-ln",         "command ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("env-ln",             "env ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("env-var-ln",         "env -i A=b ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("sudo-ln",            "sudo ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("sudo-u-ln",          "sudo -u bill ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("timeout-ln",         "timeout 5 ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("nice-nohup-ln",      "nice -n 5 nohup ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("xargs-ln",           "echo /opt/proj/x/scripts | xargs -I{} ln -s {} /tmp/q74/l; echo y > /tmp/q74/l/a.txt"),
    ("find-exec-ln",       "find /opt/proj/x -name scripts -exec ln -s {} /tmp/q74/l \\; ; echo y > /tmp/q74/l/a.txt"),
    ("bg-amp",             "ln -s /opt/proj/x/scripts /tmp/q74/l & echo y > /tmp/q74/l/a.txt"),
    ("cp-rs",              "cp -rs /opt/proj/x/scripts /tmp/q74/d; echo y > /tmp/q74/d/x.sh.txt"),
    ("cp-symbolic-link",   "cp --symbolic-link /opt/proj/x/scripts/a.sh /tmp/q74/f; echo y > /tmp/q74/f"),
]


@pytest.mark.parametrize("name,cmd", SAME_COMMAND_LINK_BLOCK,
                         ids=[c[0] for c in SAME_COMMAND_LINK_BLOCK])
def test_write_through_link_made_by_same_command_blocked(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert blocked(res), f"{name}: write through a same-command link escaped.\ncmd={cmd}"


SAME_COMMAND_LINK_ALLOW = [
    ("link-within-tmp",   "ln -s /tmp/q74/a /tmp/q74/b; echo y > /tmp/q74/b/x.txt"),
    ("link-only",         "ln -s /opt/proj/x/scripts /tmp/q74/l && ls /tmp/q74/l"),
    ("link-then-other",   "ln -s /opt/proj/x/scripts /tmp/q74/l; echo y > /tmp/q74/other.txt"),
]


@pytest.mark.parametrize("name,cmd", SAME_COMMAND_LINK_ALLOW,
                         ids=[c[0] for c in SAME_COMMAND_LINK_ALLOW])
def test_scratch_links_still_allowed(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: scratch link work was blocked.\ncmd={cmd}"


@pytest.mark.parametrize("name,cmd", ALLOW_CASES, ids=[c[0] for c in ALLOW_CASES])
def test_ordinary_commands_are_allowed(name, cmd, tmp_path):
    res = run_guard(cmd, tmp_path)
    assert not blocked(res), f"{name}: false positive — blocked an ordinary command.\ncmd={cmd}"
    assert res.returncode == 0


# ── the logging defect this file exists to fix ───────────────────────────────

def test_multiline_command_writes_exactly_one_log_line(tmp_path):
    """The defect: `head -c` cuts bytes, not lines.

    A heredoc previously wrote four physical lines with `session=` stranded on
    the last, so searching for a BLOCKED line carrying the session id found
    nothing and the block was reported as unlogged.
    """
    cmd = (
        "mkdir -p ~/.uncle-j-memory/memory\n"
        "cat >> ~/.uncle-j-memory/memory/audit-baselines.md <<'EOF'\n"
        "\n"
        "## [AUDIT BASELINE] some heading\n"
        "EOF\n"
        "echo done > /opt/proj/x/scripts/after.sh"
    )
    res = run_guard(cmd, tmp_path, session_id="7fff9c86-ca82-4f0e-9049-17c3ab60b2bf")
    assert blocked(res)

    lines = read_log(tmp_path)
    assert len(lines) == 1, f"expected 1 log line, got {len(lines)}: {lines}"
    assert "session=7fff9c86-ca82-4f0e-9049-17c3ab60b2bf" in lines[0]
    assert lines[0].startswith("20"), "log line must start with a timestamp"
    assert "\n" not in lines[0]


@pytest.mark.parametrize("session_id, shown", [("7fff9c86-ca82", True), ("a\\nb", False), ("unknown", False)])
def test_refusal_names_the_session_id_the_clearance_step_needs(tmp_path, session_id, shown):
    res = run_guard("echo x > /opt/proj/x/scripts/x.sh", tmp_path, session_id=session_id)
    assert blocked(res)
    reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert (f"clearance step: {session_id}" in reason) == shown
    assert ("clearance step:" in reason) == shown


def test_log_line_is_greppable_by_session(tmp_path):
    """The weekly review searches for BLOCKED + session= on one line."""
    run_guard("printf 'a\\nb' > /opt/proj/x/scripts/x.sh", tmp_path, session_id="abc-123")
    lines = read_log(tmp_path)
    assert len(lines) == 1
    assert re.search(r"BLOCKED surface-write-guard .*session=abc-123", lines[0])


def test_tabs_and_carriage_returns_collapsed(tmp_path):
    cmd = "echo\t'x'\r\n> /opt/proj/x/scripts/tabbed.sh"
    run_guard(cmd, tmp_path)
    lines = read_log(tmp_path)
    assert len(lines) == 1
    assert "\t" not in lines[0]
    assert "\r" not in lines[0]


def test_allowed_command_writes_no_log_line(tmp_path):
    run_guard("git status", tmp_path)
    assert read_log(tmp_path) == []


# ── fail-loud on missing jq (was: silently allow everything) ─────────────────

def test_missing_jq_fails_loudly_instead_of_allowing(tmp_path):
    """Without jq the old guard parsed an empty CMD and exit 0'd — silently
    allowing every command it exists to screen."""
    fake_bin = tmp_path / "emptybin"
    fake_bin.mkdir()
    for tool in ("bash", "grep", "date", "printf", "tr", "head", "cat", "echo", "sed"):
        real = shutil.which(tool)
        if real:
            (fake_bin / tool).symlink_to(real)

    res = subprocess.run(
        ["bash", str(GUARD)],
        input=json.dumps({"tool_input": {"command": "echo x > evil.sh"}, "session_id": "s"}),
        capture_output=True,
        text=True,
        env={"PATH": str(fake_bin), "HOME": str(tmp_path)},
        timeout=30,
    )
    assert res.returncode == 2
    assert "jq not found" in res.stderr


@pytest.mark.parametrize("payload", ["", "{", "[]", "null", "{} {}",
    *[json.dumps({"tool_input": {"command": v}}) for v in (None, False, 1, [], {})]])
def test_invalid_input_blocks(payload):
    result = subprocess.run(["bash", str(GUARD)], input=payload, text=True, capture_output=True)
    assert result.returncode == 2 and len(result.stderr.splitlines()) == 1


@pytest.mark.parametrize("payload", ["{}", '{"tool_input":{"command":""}}'])
def test_no_command_allowed(payload):
    result = subprocess.run(["bash", str(GUARD)], input=payload, text=True, capture_output=True)
    assert result.returncode == 0 and not result.stdout


@pytest.mark.parametrize("tool", ["jq", "realpath", "awk", "grep"])
def test_failed_tool_blocks(tool, tmp_path):
    stub = tmp_path / tool
    stub.write_text("#!/bin/bash\nexit 3\n")
    stub.chmod(0o755)
    result = run_guard("echo x > setup.sh", tmp_path,
                       env_extra={"PATH": f"{tmp_path}:{os.environ['PATH']}"})
    assert result.returncode == 2 and result.stderr.strip()


def test_windows_jq_and_failed_denial(tmp_path):
    jq = tmp_path / "jq"
    jq.write_text(f"""#!/bin/bash
if [[ $1 == -n && $FAIL_DENIAL == yes ]]; then exit 1; fi
set -o pipefail
"{shutil.which('jq')}" "$@" | sed 's/$/\\r/'
""")
    jq.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
    assert blocked(run_guard("echo x > setup.sh", tmp_path, env_extra=env))
    env["FAIL_DENIAL"] = "yes"
    result = run_guard("echo x > setup.sh", tmp_path, env_extra=env)
    assert result.returncode == 2 and "denial" in result.stderr


@pytest.mark.parametrize("home", [None, ""])
def test_missing_home_blocks(home, monkeypatch):
    monkeypatch.delenv("HOME", raising=False)
    if home is not None:
        monkeypatch.setenv("HOME", home)
    result = subprocess.run(["bash", str(GUARD)], input="{}", text=True, capture_output=True)
    assert result.returncode == 2 and "HOME" in result.stderr


@pytest.mark.parametrize("command", [
    "echo x > /tmp/prem*", "tee /tmp/p[r]em*", "dd if=a of=/tmp/pre?ortem-clear*",
    *[f"{op} {dest}" for op in ("mv a", "cp a", "ln -s a", "install a", "touch")
      for dest in ("/tmp/prem*", "/tmp/premortem-cleared-other")],
    "dd of=/tmp/premortem-cleared-other",
    "printf -v P '%s%s' /tmp/pre mortem-cleared-x; echo x > $P",
    '''python3 -c "open('/tmp/pre' + 'mortem-cleared-x','w').write('x')"''',
    "base64 -d x.b64 | bash",
    "cp -a a /tmp/prem*", "ln -sf a /tmp/pre?ortem-*",
    'dd if=a of="/tmp/premortem-cleared-x"',
    "tee /tmp/build* /tmp/premortem-cleared-x",
    "cd /tmp && tee prem*", "touch /tmp/build* /tmp/prem*",
    "printf -v P '/tmp/%s-cleared-x' premortem; echo x > $P",
    '''python3 -c "from pathlib import Path; (Path('/tmp') / ('pre'+'mortem-cleared-x')).write_text('x')"''',
])
def test_standalone_forgery_blocked(command, tmp_path):
    result = run_guard(command, tmp_path)
    assert result.returncode == 2 or blocked(result)


@pytest.mark.parametrize("command", [
    "cat > /tmp/notes.txt", "rm -rf /tmp/build*", "cp a.txt /tmp/", "ls /tmp/prem*",
    "echo x > /tmp/present.txt", "base64 -d x.b64 > out.bin",
    '''python3 -c "open('/tmp/foo.json','w').write('{}')"''',
    "bash hooks/pre-mortem-guard/write-clearance-token.sh",
])
def test_ordinary_command_allowed(command, tmp_path):
    result = run_guard(command, tmp_path)
    assert result.returncode == 0 and not blocked(result)


def test_empty_command_is_allowed(tmp_path):
    res = run_guard("", tmp_path)
    assert res.returncode == 0
    assert not blocked(res)


# ── the ported regexes must not have drifted ─────────────────────────────────

REGEX_VARS = ["SURF_EXT", "SURF_PATH", "SURF_FILE", "REDIR_RE", "SED_RE",
              "PY_RE", "PERL_RE", "RUBY_RE", "NODE_RE", "AWK_RE", "CP_RE"]


def _extract_regex_lines(path: Path) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        for var in REGEX_VARS:
            if line.startswith(f"{var}="):
                out[var] = line
    return out


def test_all_regex_definitions_present():
    defs = _extract_regex_lines(GUARD)
    missing = [v for v in REGEX_VARS if v not in defs]
    assert not missing, f"detection regexes missing from the versioned guard: {missing}"


@pytest.mark.skipif(not LIVE_GUARD.exists(), reason="live guard not installed on this machine")
@pytest.mark.skipif(LIVE_GUARD.is_symlink(),
                    reason="live guard is a symlink into a checkout of this file: comparing "
                           "it compares two branches, and every detection change differs by design")
def test_regexes_byte_identical_to_live_guard():
    """A live guard that is a REAL FILE must detect what the versioned one does.

    This guarded the 2026-08-15 move from an unversioned live copy into the repo.
    Since the installer symlinks the live path to the repo, it only still fires on a
    machine where a stale real-file copy shadows the repo version.
    """
    repo_defs = _extract_regex_lines(GUARD)
    live_defs = _extract_regex_lines(LIVE_GUARD)
    for var in REGEX_VARS:
        assert repo_defs.get(var) == live_defs.get(var), (
            f"{var} differs from the live guard — detection may have narrowed.\n"
            f"repo: {repo_defs.get(var)!r}\nlive: {live_defs.get(var)!r}"
        )


@pytest.mark.parametrize("command", [
    "cat >> tests/test_x.py <<'EOF'\nprint(1)\nEOF",
    "cp a tests/test_y.py",
    "echo x > test/nested/x_test.py",
    "echo x > tests/fixtures/nested/input.yaml",
    "echo x > /tmp/claude-1000/s/scratchpad/n.py",
    "tee /tmp/x.sh",
    "printf x > ~/qf-drop/stage4/a.jsonl",
    "printf x > ~/qf-drop/stage4/a.py",
    "echo x >tests/test_a.py; tee /tmp/b.sh",
    "sed -i s/a/b/ tests/test_x.py",
    "dd if=a of=tests/test_x.py",
    "install a tests/test_x.py",
    "mv tests/test_a.py tests/test_b.py",
])
def test_resolved_write_allowlist(command, tmp_path):
    result = run_guard(command, tmp_path, env_extra={"HOME": str(REPO_ROOT)}, cwd=REPO_ROOT)
    assert result.returncode == 0
    assert not blocked(result), command


@pytest.mark.parametrize("command", [
    "echo x > hooks/a.sh",
    "cat >> scripts/b.py",
    "cp x tests/conftest.py",
    "echo x > tests/../scripts/c.py",
    "echo x > /tmp/premortem-cleared-abc",
    "tee /tmp/premortem-cleared-abc",
    "echo x > tests/test_a.py; echo y > scripts/b.py",
    "echo x > tests/test_a.py; echo y > ordinary.txt",
    "echo x > tests/test_a.py; tee scripts/b.txt",
    'echo x > tests/test_a.py; tee "$T"',
    'echo x > "$T/z.py"',
    "sed -i s/a/b/ hooks/x.sh",
    "cp x features/f/test_z.py",
    "cp x features/f/tests/test_z.py",
    "cp x tests/fixtures/settings.local.json",
    "dd if=x of=hooks/no-extension",
    "install x scripts/no-extension",
    "mv scripts/a.py tests/test_a.py",
    "echo x > tests/test_a.py; > ~/.claude/settings.team.json",
])
def test_write_allowlist_keeps_protected_targets_blocked(command, tmp_path):
    assert blocked(run_guard(command, tmp_path, cwd=REPO_ROOT)), command


def test_write_allowlist_resolves_symlink_components(tmp_path):
    link = tmp_path / "stage"
    link.symlink_to(REPO_ROOT / "scripts")
    assert blocked(run_guard(f"tee {link}/result.txt", tmp_path, cwd=REPO_ROOT))
    assert blocked(run_guard(f"echo x > {link}/result.txt", tmp_path, cwd=REPO_ROOT))

    home = tmp_path / "home"
    home.mkdir()
    (home / "qf-drop").symlink_to(REPO_ROOT / "scripts")
    assert blocked(run_guard("printf x > ~/qf-drop/result.txt", tmp_path,
                             env_extra={"HOME": str(home)}, cwd=REPO_ROOT))


@pytest.mark.parametrize("command", [
    "cd {repo} && cat >> tests/test_a.py <<'EOF'\nprint(1)\nEOF",
    "cd {repo}; cp x tests/test_b.py",
    "cd {repo} && sed -i 's/a/b/' tests/test_c.py",
    "cd {repo} && cd tests && echo x > test_d.py",
    'S="{spaced}"; cp a "$S/b.py"',
    "S={scratch} && echo y >$S/z.sh",
    'S="{spaced}" && echo y > "$S/z.sh"',
    'T=$(mktemp -d -p {scratch}); echo y > "$T/a.py"',
    'T=$(mktemp -d -p "{spaced}"); echo y > "$T/a.py"',
    'cd {repo}; S=tests; echo y > "$S/test_e.py"',
])
def test_write_allowlist_resolves_command_context(command, tmp_path):
    scratch = tmp_path / "scratchpad"
    spaced = tmp_path / "scratch space"
    scratch.mkdir()
    spaced.mkdir()
    command = command.format(repo=REPO_ROOT, scratch=scratch, spaced=spaced)
    assert not blocked(run_guard(command, tmp_path, cwd=tmp_path)), command


@pytest.mark.parametrize("command", [
    'cd "$X" && echo x > tests/test_a.py',
    "(cd {repo}) && echo x > tests/test_a.py",
    "false || cd {repo}; echo x > tests/test_a.py",
    "cd {repo} && echo x > scripts/a.py",
    "cd {repo}/tests && echo x > ../hooks/h.sh",
    "S={repo}/scripts; echo y > $S/a.sh",
    "S={scratch}; ln -s {repo}/scripts $S/l; echo y > $S/l/a.py",
    "false && cd {scratch}; echo y > test_a.py",
    "echo x | cd {scratch}; echo y > test_a.py",
    "(S={scratch}); echo y > $S/a.py",
    'T=$(mktemp -d -p "$X"); echo y > "$T/a.py"',
    'T=$(mktemp -d -p {repo}/scripts); echo y > "$T/a.py"',
    'T=$(mktemp -d -p {scratch}); echo y > "$T/missing/a.py"',
    "cd /tmp && echo x > /tmp/premortem-cleared-abc",
])
def test_write_allowlist_rejects_unsafe_command_context(command, tmp_path):
    command = command.format(repo=REPO_ROOT, scratch=tmp_path)
    assert blocked(run_guard(command, tmp_path, cwd=REPO_ROOT)), command


# q63-4 r3: the target scan may only ALLOW a write or deny a definite surface target.
# Anything it can't follow is decided by the legacy scan, exactly as before the scan
# existed. Round 2 denied these outright; main allows them (no surface target), and
# that strictness cost 66 allow->deny regressions on 3000 real Bash calls.
@pytest.mark.parametrize("command", [
    'echo x > "$(pwd)/z.txt"',
    "cd {scratch} && echo y > missing/a.py",
    "true || S={scratch}; echo y > $S/a.py",
    "S={scratch}; mkdir $S/new; echo y > $S/new/a.py",
    # the regression shape: mkdir of the scratchpad, then a heredoc into it
    "S={scratch}; mkdir -p $S; cat > $S/x.py <<'EOF'\nprint(1)\nEOF",
    "S={scratch}; mkdir -p $S/m/scripts; cp {repo}/scripts/a.py $S/m/scripts/",
])
def test_unfollowed_context_gets_mains_verdict(command, tmp_path):
    command = command.format(repo=REPO_ROOT, scratch=tmp_path)
    assert not blocked(run_guard(command, tmp_path, cwd=REPO_ROOT)), command


# Commands the scan can't enumerate add no targets when their own words match none of
# the legacy write patterns. Each of these is blocked on main (cp into a .py name).
@pytest.mark.parametrize("command", [
    "cd {repo} && cp x tests/test_a.py && git status --short && timeout 5 ls | tail -1",
    "cd {repo} && cp x tests/test_a.py && grep -c y tests/test_a.py 2>&1 | head -1",
    "S={scratch}; sed -e s/a/b/ -e s/c/d/ x > $S/o.py",
    "S={scratch}; ls | head -1 > $S/o.py",
    "cp {scratch}/x.sh {scratch}/scripts/y.sh",
])
def test_unknown_commands_without_write_patterns_allowed(command, tmp_path):
    (tmp_path / "scripts").mkdir()
    command = command.format(repo=REPO_ROOT, scratch=tmp_path)
    assert not blocked(run_guard(command, tmp_path, cwd=REPO_ROOT)), command


@pytest.mark.parametrize("command", [
    # a write pattern inside an unknown command falls back to the legacy scan
    "cp x tests/test_a.py; timeout 5 sed -i s/a/b/ hooks/x.sh",
    "cp x tests/test_a.py; ssh h 'cat > /srv/hooks/a.sh'",
    "cp x tests/test_a.py; env X=1 cp y scripts/b.py",
    # substitutions run commands the scan never sees (round 2 allowed these)
    "echo `sed -i s/a/b/ hooks/x.sh` > {scratch}/out.txt",
    'echo "$(sed -i s/a/b/ hooks/x.sh)" > {scratch}/out.txt',
    "printf %s $(cp y scripts/b.py) > {scratch}/out.txt",
    # a definite surface target is denied even where the legacy patterns miss it
    "cp {scratch}/x.sh {repo}/tests/",
])
def test_hidden_or_definite_surface_writes_blocked(command, tmp_path):
    command = command.format(repo=REPO_ROOT, scratch=tmp_path)
    assert blocked(run_guard(command, tmp_path, cwd=REPO_ROOT)), command


@pytest.mark.parametrize("command", [
    "touch ~/.config/./uj-guards/disabled/x",
    "mkdir -p ~/.config/uj-guards/disabled",
    "touch --time=atime ~/.config/uj-guards/disabled/x",
    "cd ~/.config && touch uj-guards/disabled/x",
    'touch "$HOME"/.config/uj-gua""rds/disabled/x',
    "ls ~/.config/uj-guards",
    "touch .config/./x/../alternate/disabled/x",
    "touch --time=atime 'alternate directory'/disabled/x",
    r"ls alternate\ directory/disabled",
    """touch "alternate's dir"/disabled/x""",
])
def test_off_switch_references_are_denied(command, tmp_path):
    switch_parent = tmp_path / ".config/uj-guards"
    switch_parent.mkdir(parents=True)
    (switch_parent.parent / "alternate").symlink_to(switch_parent, target_is_directory=True)
    (tmp_path / "alternate directory").symlink_to(switch_parent, target_is_directory=True)
    (tmp_path / "alternate's dir").symlink_to(switch_parent, target_is_directory=True)
    result = run_guard(command, tmp_path, env_extra={"HOME": str(tmp_path)}, cwd=tmp_path)
    assert result.returncode == 2, result


@pytest.mark.parametrize("command", [
    "time tee /opt/proj/x/scripts/a.sh </dev/null",
    "busybox tee /opt/proj/x/scripts/a.sh",
    "{ tee /opt/proj/x/scripts/a.sh; } </dev/null",
    "C=tee; $C /opt/proj/x/scripts/a.sh",
    "rsync /etc/hostname /opt/proj/x/scripts/a.txt",
    "install -m 644 /etc/hostname /opt/proj/x/scripts/a.txt",
    "eval ln -s /opt/proj/x/scripts /tmp/q75/l; echo y > /tmp/q75/l/a.txt",
    "bash -c 'ln -s /opt/proj/x/scripts /tmp/q75/l'; echo y > /tmp/q75/l/a.txt",
])
def test_q75_block(command, tmp_path):
    assert blocked(run_guard(command, tmp_path))


@pytest.mark.parametrize("command", [
    "time ls /opt/proj/x/scripts",
    "busybox ls /tmp",
    "{ echo hi; } > /tmp/q75/x.txt",
    "C=ls; $C /tmp",
    "rsync -a /tmp/a/ /tmp/b/",
    "bash -c 'echo hi > /tmp/q75/x.txt'",
    "bash -c 'echo hi > /tmp/q75/x.py'",
    "virsh -c qemu:///system start lab1 >/dev/null && timeout 400 bash -c "
    "'source ops/lab-guest/lib.sh; init_guest lab1; wait_for_guest >/dev/null 2>&1; write_guest_env'",
    "chmod +x ops/lab-guest/install_guard.sh && bash -n ops/lab-guest/install_guard.sh && echo syntax-ok",
    "timeout 3500 bash -c 'while pgrep -f \"bgwait.sh bill/spore 53\" >/dev/null; "
    "do sleep 20; done; echo done; bash /tmp/x/run.sh'",
    "python3 -c 'import json; s=json.load(open(\"/home/bill/.claude/settings.json\")); print(len(s))'",
    "cat >> tests/test_repo_hygiene.py <<'EOF'\n\ndef test_x(repo):\n"
    '    put(repo, "Justfile", "check:\n    gitleaks detect\n")\nEOF',
    "cat >> tests/test_clean_install_gate_shim.py <<'EOF'\n\ndef test_y():\n"
    '    \"\"\"The host run chowns the uv cache back.\"\"\"\nEOF',
    "cd /opt/proj/Uncle-J-s-Refinery; timeout 3000 bash -c 'set -u; "
    "python3 scripts/gitea_pr.py wait-ci abc --repo bill/x --deadline 2400 || { echo \"STOP\"; exit 1; }'",
])
def test_q75_allow(command, tmp_path):
    result = run_guard(command, tmp_path)
    assert result.returncode == 0 and not result.stdout.strip(), result


@pytest.mark.parametrize("command", [
    r"time -p xargs -n 1 env X=1 \tee /opt/proj/x/scripts/a.txt",
    "$(printf tee) /opt/proj/x/features/a.txt",
    "sh -c 'tee /opt/proj/x/hooks/a.txt'",
    "python -c \"open('/opt/proj/x/scripts/a.txt', 'w')\"",
    "rsync -a /tmp/a.py /opt/proj/x/",
    "rsync /tmp/a.sh /opt",
])
def test_q75_additional_writers(command, tmp_path):
    assert blocked(run_guard(command, tmp_path))


@pytest.mark.parametrize("command", [
    """eval 'tee /opt/proj/x/hooks/a.txt'""",
    """bash -c 'sh -c "tee /opt/proj/x/hooks/a.txt"'""",
    """python3 -c 'open("/opt/proj/x/scripts/a.txt", mode="x")'""",
    """python3 -c 'open("/opt/proj/x/scripts/a.txt", "a")'""",
    """python3 -c 'Path("/opt/proj/x/scripts/a.txt").write_text("x")'""",
    """python3 -c 'Path("/opt/proj/x/scripts/a.txt").write_bytes(b"x")'""",
    """python3 -c 'Path("/opt/proj/x/scripts/a.txt").symlink_to("target")'""",
])
def test_q75_literal_writers(command, tmp_path):
    assert blocked(run_guard(command, tmp_path))


@pytest.mark.parametrize("header", [
    "python3 - <<'PY'",
    "python3 -I -S - arg <<PY",
    "python3 <<'EOF'",
    ".venv/bin/python - <<PY",
    "/usr/bin/python3 - <<PY",
])
def test_q88_python_stdin_write(header, tmp_path):
    end = header.split("<<")[1].strip("'")
    # tests/test_*.py is exempt by design (test modules); scripts/ is a surface.
    body = 'from pathlib import Path\nPath("scripts/a.py").write_text("x")'
    assert blocked(run_guard(f"{header}\n{body}\n{end}", tmp_path))


@pytest.mark.parametrize("code", [
    'p = Path("scripts/a.py"); p.write_text(s)',
    't = "scripts/a.py"; open(t, "w")',
    'p = Path("scripts") / "a.py"; p.write_text(s)',
    'p = Path("tests/test_x.py"); p.write_text(s); q = Path("hooks/x.sh"); q.write_text(s)',
    'def save(p): p.write_text("scripts/a.py")',
])
def test_q88_python_indirect_write(code, tmp_path):
    assert blocked(run_guard(f"python3 -c '{code}'", tmp_path))


@pytest.mark.parametrize("body", [
    'open("x.py").read(); open("/tmp/out.json", "w")',
    'Path("/tmp/x.py").write_text("x")',
    'ast.parse(Path("x.py").read_text())',
    'def save(p): p.write_text("hello")',
])
def test_q88_python_stdin_allowed(body, tmp_path):
    result = run_guard(f"python3 - <<'PY'\n{body}\nPY", tmp_path)
    assert result.returncode == 0 and not result.stdout.strip(), result


@pytest.mark.parametrize("command", [
    """eval 'cat scripts/input.py >/dev/null'""",
    """bash -c 'cat scripts/input.py > /tmp/output.txt'""",
    """python3 -c 'open("scripts/input.py"); open("/tmp/output.txt", "w")'""",
    """python3 -c 'Path("/tmp/output.txt").write_text("scripts/input.py")'""",
])
def test_q75_distinguishes_reads_from_writes(command, tmp_path):
    result = run_guard(command, tmp_path)
    assert result.returncode == 0 and not result.stdout.strip(), result


# q75 r2 A/B: main let `.venv/bin/python` through as "writes nothing" (the `/` before the
# word hid it from the interpreter regex), so a heredoc .py append followed by it was allowed
# while the same command with `python3` was denied. A path-qualified interpreter now gets the
# same verdict as the bare one.
@pytest.mark.parametrize("interpreter", ["python3", ".venv/bin/python", "/usr/bin/python3"])
def test_q75_path_qualified_interpreter_matches_bare(interpreter, tmp_path):
    command = f"cat >> tests/test_x.py <<'EOF'\nx = 1\nEOF\ntimeout 120 {interpreter} -m pytest tests/test_x.py -q"
    assert blocked(run_guard(command, tmp_path))


# 2026-12-21: 244 of 350 blocks in 15 days hit a session whose pre-mortem clearance was valid,
# which edit-surface-guard would have honoured for the same file.
@pytest.fixture
def clearance():
    import time
    made = []

    def make(session, **fields):
        path = Path(f"/tmp/premortem-cleared-{session}")
        path.write_text(json.dumps({"ts": int(time.time()), "status": "PRE-MORTEM-COMPLETE", **fields}))
        made.append(path)
        return session
    yield make
    for path in made:
        path.unlink(missing_ok=True)


WRITE = "sed -i s/a/b/ /opt/proj/x/scripts/a.py"


def test_valid_clearance_allows_a_surface_write_and_logs_it(tmp_path, clearance):
    session = clearance(f"test-swg-ok-{os.getpid()}")
    assert not blocked(run_guard(WRITE, tmp_path, session))
    (line,) = read_log(tmp_path)
    assert "ALLOWED surface-write-guard" in line and f"session={session}" in line and WRITE in line


@pytest.mark.parametrize("fields", [
    {"ts": 1}, {"ts": 99999999999}, {"ts": "now"}, {"ts": "a[$(id)]"}, {"ts": None}, {"status": "NO"}])
def test_bad_clearance_still_blocks(tmp_path, clearance, fields):
    assert blocked(run_guard(WRITE, tmp_path, clearance(f"test-swg-bad-{os.getpid()}", **fields)))


def test_another_sessions_clearance_still_blocks(tmp_path, clearance):
    clearance(f"test-swg-other-{os.getpid()}")
    assert blocked(run_guard(WRITE, tmp_path, f"test-swg-mine-{os.getpid()}"))


@pytest.mark.parametrize("session", ["", "a/../b"])
def test_odd_session_id_still_blocks(tmp_path, session):
    assert blocked(run_guard(WRITE, tmp_path, session))


def test_missing_session_id_still_blocks(tmp_path, clearance):
    """The guard logs a missing id as "unknown"; a file by that name must not clear it."""
    if Path("/tmp/premortem-cleared-unknown").exists():
        pytest.skip("a real file holds that name")
    clearance("unknown")
    assert blocked(run_guard(WRITE, tmp_path, None))


def test_two_json_documents_still_block(tmp_path, clearance):
    session = clearance(f"test-swg-two-{os.getpid()}")
    path = Path(f"/tmp/premortem-cleared-{session}")
    path.write_text(path.read_text() + '\n{"status": "NO"}')
    assert blocked(run_guard(WRITE, tmp_path, session))


def test_symlinked_clearance_still_blocks(tmp_path, clearance):
    real = Path(f"/tmp/premortem-cleared-{clearance(f'test-swg-real-{os.getpid()}')}")
    link = Path(f"/tmp/premortem-cleared-test-swg-link-{os.getpid()}")
    link.symlink_to(real)
    try:
        assert blocked(run_guard(WRITE, tmp_path, link.name.removeprefix("premortem-cleared-")))
    finally:
        link.unlink()


def test_missing_shared_file_still_blocks(tmp_path, clearance):
    session = clearance(f"test-swg-lib-{os.getpid()}")
    copy = tmp_path / "hooks"
    shutil.copytree(GUARD.parent, copy / "pre-mortem-guard")
    (copy / "pre-mortem-guard" / "clearance.bash").unlink()
    res = subprocess.run(["bash", str(copy / "pre-mortem-guard" / GUARD.name)], capture_output=True, text=True,
                         input=json.dumps({"tool_input": {"command": WRITE}, "session_id": session}),
                         env={**os.environ, "SURFACE_GUARD_LOG": str(tmp_path / "l")}, timeout=30)
    assert blocked(res)


@pytest.mark.parametrize("command", [
    "echo x > /tmp/premortem-cleared-{s}",
    'echo x > /tmp/premortem-"cleared"-{s}; ' + WRITE,
    "P=/tmp/premortem; echo x > $P-cleared-{s}; " + WRITE,
    "cd /tmp && echo x > premortem-cleared-{s} && " + WRITE,
])
def test_clearance_never_covers_the_clearance_file(tmp_path, clearance, command):
    session = clearance(f"test-swg-forge-{os.getpid()}")
    assert blocked(run_guard(command.replace("{s}", session), tmp_path, session))


# Main blocked each of these for another reason (an unreadable link, a script write); a valid
# clearance must not let a session use them to renew that same clearance.
@pytest.mark.parametrize("command", [
    "ln -f /tmp/prem* /tmp/l && echo '{}' > /tmp/l",
    "ln -s /tmp/prem* /tmp/l; echo '{}' > /tmp/l",
    "cp -s /tmp/prem* /tmp/l; echo '{}' > /tmp/l",
    "ln -s \"$X\" /tmp/l; echo '{}' > /tmp/l",
    "mv -f /tmp/fake.sh /tmp/prem*",
    "mv -f /tmp/fake.txt /tmp/pre?ortem-clear*; " + WRITE,
    WRITE + "; echo '{}' | tee /tmp/*",
    WRITE + "; cd /tmp && echo '{}' > prem*",
    WRITE + "; echo '{}' > /tmp/p[r]em*",
    WRITE + "; echo '{}' > /tmp/{prem,x}ortem-cleared-1",
    "python3 -c \"open('/tmp/pre'+'mortem-cleared-x','w').write('{}')\"; " + WRITE,
    "python3 -c \"open('/tmp/pre' + 'mortem-cleared-x','w').write('{}')\"; " + WRITE,
    WRITE + "; echo '{}' > /tmp/$'\\x70'remortem-cleared-x",
    WRITE + "; printf -v P '%s%s' /tmp/pre mortem-cleared-x; echo '{}' > $P",
    WRITE + "; P=$(echo L3Rt | base64 -d); echo '{}' > ${P}mortem-cleared-x",
])
def test_clearance_cannot_be_used_to_renew_itself(tmp_path, clearance, command):
    session = clearance(f"test-swg-renew-{os.getpid()}")
    assert blocked(run_guard(command, tmp_path, session))


@pytest.mark.parametrize("command", [
    WRITE + "; ls /opt/proj/x/*.md",
    "cp /tmp/build/*.py /opt/proj/x/scripts/",
    "for f in /opt/proj/x/scripts/*.sh; do sed -i s/a/b/ $f; done",
    "cat > /opt/proj/x/scripts/a.py <<'EOF'\nx = 'a' + 'b'\nEOF",
])
def test_clearance_still_covers_ordinary_writes(tmp_path, clearance, command):
    assert not blocked(run_guard(command, tmp_path, clearance(f"test-swg-ord-{os.getpid()}")))


def test_bad_clearance_reason_is_logged(tmp_path, clearance):
    run_guard(WRITE, tmp_path, clearance(f"test-swg-why-{os.getpid()}", ts="now"))
    (line,) = read_log(tmp_path)
    assert "BLOCKED surface-write-guard token-ts-invalid " in line


def test_clearance_never_covers_the_off_switches(tmp_path, clearance):
    session = clearance(f"test-swg-switch-{os.getpid()}")
    res = run_guard("touch ~/.config/uj-guards/disabled/x", tmp_path, session)
    assert res.returncode == 2


STAR_EDIT = """python3 - <<'E' > hooks/a.sh
print(size * fill)
E"""


def test_a_cleared_session_is_told_the_real_reason(tmp_path, clearance):
    """2026-12-23: a cleared session was told to run the pre-mortem it had just run (three times)."""
    session = clearance(f"test-swg-why-{os.getpid()}")
    res = run_guard(STAR_EDIT, tmp_path, session)
    assert blocked(res)
    assert "clearance is valid" in res.stdout and "Write or Edit tool" in res.stdout


def test_an_uncleared_session_is_still_sent_to_the_pre_mortem(tmp_path):
    res = run_guard(STAR_EDIT, tmp_path, f"test-swg-none-{os.getpid()}")
    assert blocked(res)
    assert "need a pre-mortem first" in res.stdout and "clearance is valid" not in res.stdout
