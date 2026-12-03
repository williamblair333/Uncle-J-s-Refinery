"""features/product-quality/hooks/pr-gate-guard.sh: which commands open a PR (2026-12-03,
quality framework Stage 1 item 5).

Before: the regex matched `gh pr create` only at the start or after `;`, `&`, `|`, so any
environment prefix (including the hook's own documented `PRODUCT_GATE_OVERRIDE=1 gh pr
create`) skipped the gate, `tea` was never seen, and a separator inside quotes or after `#`
matched a mere mention. Every case runs the real hook in a repo where the gate must block
(PRODUCT.md, a runtime change, no gate report), so exit 2 means "matched", 0 means "not".
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "features" / "product-quality" / "hooks" / "pr-gate-guard.sh"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    _git(p, "init", "-q", "-b", "main")
    _git(p, "config", "user.email", "t@example.invalid")
    _git(p, "config", "user.name", "t")
    (p / "PRODUCT.md").write_text("# demo\n")
    _git(p, "add", ".")
    _git(p, "commit", "-qm", "base")
    _git(p, "update-ref", "refs/remotes/origin/main", "HEAD")
    (p / "tool.py").write_text("print('x')\n")
    _git(p, "add", ".")
    _git(p, "commit", "-qm", "runtime change")
    return p


def _hook(project, command, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k != "PRODUCT_GATE_OVERRIDE"}
    env.update(env_extra or {})
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run(["bash", str(HOOK)], cwd=project, input=payload,
                          capture_output=True, text=True, env=env)


GATED = [
    "gh pr create",
    "gh pr create --title x --body y",
    "true; gh pr create",
    "cd . && gh pr create",
    "false || gh pr create",
    "echo hi | gh pr create",
    "sudo gh pr create",
    "echo hi\ngh pr create",
    "(gh pr create)",
    "FOO=1 gh pr create",
    "FOO=1 BAR='a b' gh pr create",
    "env FOO=1 gh pr create",
    "cd . && GH_REPO=x/y gh pr create",
    "tea pr create",
    "tea pulls create --title x",
    "FOO=1 tea pulls create",
    "true # comment\ngh pr create",
    # `<` and `>` end a word (PR #474 review: `gh pr create>out` kept `>` in the word)
    "gh pr create>out",
    "gh pr create --title x>out",
    "gh pr create 2>err",
    "gh pr create</dev/null",
    "gh pr create>>log 2>&1",
    ">out gh pr create",
    "2>/dev/null gh pr create",
]

NOT_GATED = [
    "echo gh pr create",
    'echo "x; gh pr create"',
    "echo 'a && gh pr create'",
    'git commit -m "docs: run gh pr create later"',
    "true # ; gh pr create",
    "# gh pr create",
    "gh pr list",
    "gh pr view 3",
    "tea pulls list",
    "ghx pr create",
    'printf "%s\\n" "FOO=1 gh pr create"',
]


@pytest.mark.parametrize("command", GATED)
def test_invocation_is_gated(project, command):
    r = _hook(project, command)
    assert r.returncode == 2, (command, r.stderr)
    assert "BLOCKED by product-quality gate" in r.stderr


@pytest.mark.parametrize("command", NOT_GATED)
def test_mention_is_not_gated(project, command):
    r = _hook(project, command)
    assert r.returncode == 0, (command, r.stderr)
    assert "BLOCKED" not in r.stderr


@pytest.mark.parametrize("command", [
    "PRODUCT_GATE_OVERRIDE=1 gh pr create",
    "cd . && PRODUCT_GATE_OVERRIDE=1 gh pr create --title x",
    "FOO=1 PRODUCT_GATE_OVERRIDE=1 tea pr create",
    "env PRODUCT_GATE_OVERRIDE=1 gh pr create",
])
def test_override_written_in_the_command_allows_and_is_recorded(project, command):
    r = _hook(project, command)
    assert r.returncode == 0, (command, r.stderr)
    assert "override in effect" in r.stderr and "PRODUCT_GATE_OVERRIDE=1" in r.stderr


@pytest.mark.parametrize("command", [
    "PRODUCT_GATE_OVERRIDE=1 true; gh pr create",   # override belongs to `true`, not the PR
    "PRODUCT_GATE_OVERRIDE=0 gh pr create",
    'echo "PRODUCT_GATE_OVERRIDE=1"; gh pr create',
    # an override covers only its own PR command (PR #474 review: the parser stopped at the
    # first PR command, so the second one went through ungated)
    "PRODUCT_GATE_OVERRIDE=1 gh pr create; gh pr create",
    "PRODUCT_GATE_OVERRIDE=1 gh pr create --title a && tea pr create",
    "gh pr create; PRODUCT_GATE_OVERRIDE=1 gh pr create",
])
def test_override_must_prefix_the_pr_command_itself(project, command):
    r = _hook(project, command)
    assert r.returncode == 2, (command, r.stderr)


def test_override_from_hook_environment_still_works(project):
    r = _hook(project, "gh pr create", {"PRODUCT_GATE_OVERRIDE": "1"})
    assert r.returncode == 0 and "override in effect" in r.stderr


def test_override_on_every_pr_command_allows(project):
    r = _hook(project, "PRODUCT_GATE_OVERRIDE=1 gh pr create; PRODUCT_GATE_OVERRIDE=1 tea pr create")
    assert r.returncode == 0 and "override in effect" in r.stderr


def test_hook_environment_override_covers_every_pr_command(project):
    r = _hook(project, "gh pr create; tea pr create", {"PRODUCT_GATE_OVERRIDE": "1"})
    assert r.returncode == 0 and "override in effect" in r.stderr


def test_gate_pass_report_allows(project):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=project, capture_output=True,
                          text=True, check=True).stdout.strip()
    (project / ".first-run-gate").mkdir()
    (project / ".first-run-gate" / "report.json").write_text(
        json.dumps({"state": "pass", "git_head": head}))
    r = _hook(project, "FOO=1 gh pr create")
    assert r.returncode == 0, r.stderr


# Here-documents (PR #474 review round 2): the parser read the body as shell code, so an
# apostrophe in a PR body was an unterminated quote, the parser printed nothing and the gate
# was skipped. main's regex hook caught the same command. The body is data now.
HEREDOC_GATED = [
    "gh pr create --title t --body-file - <<'EOF'\nIt doesn't matter\nEOF",
    "gh pr create --title t --body-file - <<-'EOF'\n\tIt doesn't matter\n\tEOF",
    "gh pr create --title t --body-file - <<EOF\nIt doesn't matter\nEOF",
    'gh pr create --body-file - <<"EOF"\nIt doesn\'t matter\nEOF',
    "gh pr create --title t --body-file - << EOF\nIt doesn't matter\nEOF\n",
    # two here-documents on one line; the PR command after both bodies
    "cat <<A >a; cat <<'B' >b\nit's a\nA\nb\nB\ngh pr create --body-file a",
    # the line after a terminator is code again
    "cat <<'EOF' >body\nIt doesn't matter\nEOF\ngh pr create --body-file body",
    # a line that only starts with the delimiter does not end the body
    "cat <<EOF >body\nEOF is not the end\nEOF\ngh pr create --body-file body",
    # <<< is a here-string, not a here-document: the next line is code
    "cat <<<'x' >body\ngh pr create --body-file body",
    "gh pr create --body-file - <<< \"it's here\"",
]

HEREDOC_NOT_GATED = [
    "cat <<'EOF'\ngh pr create\nEOF",
    "cat <<EOF > notes.md\nthen run: gh pr create; tea pr create\nEOF",
    "cat <<-EOF\n\tgh pr create\n\tEOF",
    "cat <<A <<B\ngh pr create\nA\ntea pr create\nB",
    # no terminator: the body runs to the end, as in bash
    "cat <<EOF\ngh pr create",
]


@pytest.mark.parametrize("command", HEREDOC_GATED)
def test_here_document_body_is_data_and_pr_still_gated(project, command):
    r = _hook(project, command)
    assert r.returncode == 2, (command, r.stderr)
    assert "BLOCKED by product-quality gate" in r.stderr


@pytest.mark.parametrize("command", HEREDOC_NOT_GATED)
def test_pr_command_inside_here_document_body_is_not_gated(project, command):
    r = _hook(project, command)
    assert r.returncode == 0, (command, r.stderr)
    assert "BLOCKED" not in r.stderr


@pytest.mark.parametrize("command", [
    'echo "unterminated; gh pr create',
    "gh pr create --title 'unterminated",
    "FOO=1 env sudo gh pr create --body \"x",
    "echo 'x\ntea pulls create",
])
def test_unparseable_command_falls_back_to_line_match_not_open(project, command):
    # A parse error used to print nothing: fail open. It now falls back to main's line-by-line
    # match (with VAR=value, sudo and env prefixes), whose answer is "match", never "override".
    r = _hook(project, command)
    assert r.returncode == 2, (command, r.stderr)
    assert "BLOCKED by product-quality gate" in r.stderr


def test_unparseable_command_without_pr_still_allowed(project):
    r = _hook(project, 'echo "unterminated; gh pr list')
    assert r.returncode == 0 and "BLOCKED" not in r.stderr


def test_unparseable_override_is_not_honoured(project):
    r = _hook(project, 'PRODUCT_GATE_OVERRIDE=1 gh pr create --title "x')
    assert r.returncode == 2, r.stderr


def test_command_longer_than_one_exec_argument_is_still_gated(project):
    # The command reached Python as one argv element; past the kernel's single-argument limit
    # (128 KiB) Python could not start and the hook failed open. It goes on stdin now.
    command = "gh pr create --title x --body '" + "x" * 200_000 + "'"
    r = _hook(project, command)
    assert r.returncode == 2, r.stderr[-500:]
    assert "BLOCKED by product-quality gate" in r.stderr
