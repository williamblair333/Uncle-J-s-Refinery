"""Tests for hooks/discipline/credential-guard.sh (PreToolUse, all tools).

Each case pipes a real hook payload into the script. UNCLE_J_PROJ_ROOT points the
block log at a temp dir, so test denials never reach the live state/hook-blocks.log.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
HOOK = _REPO / "hooks" / "discipline" / "credential-guard.sh"
SETTINGS_COMMAND = f"bash {HOOK} || exit 1"  # the shape install-reliability.sh wires
ROOT_HOME = "/ro" + "ot"
ROOT_TILDE = "~ro" + "ot"

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="hook needs jq")


def run(tool, tool_input, tmp_path, command=None):
    payload = json.dumps({"tool_name": tool, "tool_input": tool_input, "session_id": "test"})
    env = {**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)}
    return subprocess.run(command or ["bash", str(HOOK)], input=payload, capture_output=True,
                          text=True, env=env, timeout=20)


def denied(proc):
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


BLOCK = [
    ("Read", {"file_path": "/home/bill/.ssh/id_ed25519"}),
    ("Read", {"file_path": "/home/bill/.ssh/id_ed25519.pub"}),  # BLOCK_WHOLE_SSH
    ("Read", {"file_path": "/home/bill/.ssh/known_hosts"}),
    ("Read", {"file_path": "~/.aws/credentials"}),
    ("Read", {"file_path": "/home/bill/.claude/.credentials.json"}),
    ("Read", {"file_path": "/home/bill/.claude.json"}),
    ("Read", {"file_path": "/home/bill/.config/gh/hosts.yml"}),
    ("Read", {"file_path": "/opt/proj/Uncle-J-s-Refinery/.env"}),
    ("Read", {"file_path": "/srv/app/.env.production"}),
    ("Read", {"file_path": "/etc/shadow"}),
    ("Read", {"file_path": "/etc/ssh/ssh_host_ed25519_key"}),
    ("Read", {"file_path": "/proc/self/environ"}),
    ("Read", {"file_path": "C:\\Users\\bill\\.ssh\\id_rsa"}),
    ("Read", {"file_path": "/home/bill/certs/server.key"}),
    ("Read", {"file_path": "/home/bill/vault.kdbx"}),
    ("Edit", {"file_path": "/home/bill/.netrc", "old_string": "a", "new_string": "b"}),
    ("Write", {"file_path": "/home/bill/.gnupg/gpg.conf", "content": "x"}),
    ("Grep", {"pattern": "PRIVATE", "path": "/home/bill/.ssh"}),
    ("Glob", {"pattern": "/home/bill/.aws/*"}),
    ("NotebookEdit", {"notebook_path": "/root/nb.ipynb", "new_source": "x"}),
    ("Bash", {"command": "cat ~/.ssh/id_rsa"}),
    ("Bash", {"command": "cat $HOME/.netrc"}),
    ("Bash", {"command": "sudo cat /etc/shadow | head"}),
    ("Bash", {"command": "source .env && echo $TOKEN"}),
    ("Bash", {"command": "ls /root"}),
    ("Bash", {"command": f"cat {ROOT_HOME}/.bashrc"}),
    ("Bash", {"command": f"cp {ROOT_HOME}/.ssh/id_rsa /tmp/"}),
    ("Bash", {"command": f"tar czf x.tgz {ROOT_HOME}"}),
    ("Bash", {"command": f"find {ROOT_HOME} -name '*.key'"}),
    ("Bash", {"command": f'''python3 -c "print(open('{ROOT_HOME}/.ssh/id_rsa').read())"'''}),
    ("Bash", {"command": f"python3 - <<'EOF'\nimport os; print(os.listdir('{ROOT_HOME}'))\nEOF"}),
    ("Bash", {"command": f'''python3 -c "p = '{ROOT_HOME}'; open(p)"'''}),
    ("Bash", {"command": f'''python3 -c "open(f'{ROOT_HOME}/{{name}}')"'''}),
    ("Bash", {"command": '''python3 -c "from pathlib import Path; Path('/', 'root', 'x')"'''}),
    ("Bash", {"command": f'''python3 -c "from pathlib import Path; p = Path('.'); p.joinpath('{ROOT_HOME}')"'''}),
    ("Bash", {"command": '''python3 -c "import os; os.path.join('/', 'root', 'x')"'''}),
    ("Bash", {"command": f"python3 - <<'EOF'\ns = '{ROOT_HOME}'; if\nEOF"}),
    ("Bash", {"command": f"grep -e '{ROOT_HOME}' {ROOT_HOME}/notes"}),
    ("Bash", {"command": f"git commit -F {ROOT_HOME}/message"}),
    ("Bash", {"command": f"cd {ROOT_HOME}"}),
    ("Bash", {"command": f"ls {ROOT_TILDE}"}),
    ("Bash", {"command": f"echo x > {ROOT_HOME}/file"}),
    ("Bash", {"command": f"python3 - <<'EOF'\nprint(open('{ROOT_HOME}/.ssh/id_rsa').read())\nEOF"}),
    ("Bash", {"command": f'''python3 -c "import os; print(os.listdir('{ROOT_HOME}'))"'''}),
    ("Bash", {"command": f'''python3 -c "from pathlib import Path; Path('{ROOT_HOME}/x').read_text()"'''}),
    ("Bash", {"command": f'''python3 -c "import subprocess; subprocess.run(['ls', '{ROOT_HOME}'])"'''}),
    ("Bash", {"command": f'''python3 -c "import shutil; shutil.copy('{ROOT_HOME}/x', 'out')"'''}),
    ("Bash", {"command": f'''python3 -c "from glob import glob; glob('{ROOT_HOME}/*')"'''}),
    ("Bash", {"command": f'''python3 -c "print = open; print('{ROOT_HOME}/x')"'''}),
    ("Bash", {"command": f"python3 - <<EOF\nprint('$(cat {ROOT_HOME}/x)')\nEOF"}),
    ("Bash", {"command": f"python3 - <<'EOF'\npass\nEOF\ncat {ROOT_HOME}/x # EOF\nEOF"}),
    ("Bash", {"command": "tar czf /tmp/k.tgz ~/.gnupg"}),
    ("Bash", {"command": "cp ~/.docker/config.json /tmp/"}),
    ("mcp__ask_local__summarize_local", {"path": "/home/bill/.kube/config"}),
    ("mcp__live_preview__preview_publish", {"project": "p", "session": "s", "label": "x",
                                            "images": ["/tmp/a.png", "/home/bill/.ssh/id_rsa"]}),
    ("mcp__jcodemunch__index_folder", {"path": "/home/bill/.password-store"}),
    # Heredoc bodies that can still reach the file stay scanned (2026-11-29).
    ("Bash", {"command": "bash <<'EOF'\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "python3 - <<'EOF'\nprint(open('/etc/shadow').read())\nEOF"}),
    ("Bash", {"command": "cat <<'EOF' | sh\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "sudo tee /tmp/x <<'EOF'\n/etc/shadow\nEOF"}),
    ("Bash", {"command": "cat > /tmp/x <<EOF\n$(cat /etc/shadow)\nEOF"}),
    ("Bash", {"command": "cat >> notes.md <<EOF\n`cat /etc/gshadow`\nEOF"}),
    ("Bash", {"command": "cat > ~/.ssh/config <<'EOF'\nHost x\nEOF"}),
    ("Bash", {"command": "cat > a.txt <<'EOF'\nhi\nEOF\ncat /etc/shadow"}),
    ("Bash", {"command": "bash <<< 'cat /etc/shadow'"}),
    # Parser edges where a dropped body would differ from what bash runs (Codex review).
    ("Bash", {"command": "tee >(sh) <<'EOF'\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "cat <<'EOF' > >(sh)\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "cat <<EOF'x'\nEOFx\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "cat <<END-OF\nEND-OF\ncat /etc/shadow\nEND"}),
    ("Bash", {"command": "git commit -m \"x <<EOF\"\ncat /etc/shadow\nEOF"}),
    ("Bash", {"command": "git commit -m 'x <<EOF'\ncat /etc/shadow\nEOF"}),
]

ALLOW = [
    # The .pub exception is for public keys elsewhere; ~/.ssh as a whole stays closed
    # (known_hosts and config map the hosts), see BLOCK_WHOLE_SSH below.
    ("Read", {"file_path": "/opt/proj/deploy/keys/id_ed25519.pub"}),
    ("Read", {"file_path": "/etc/ssh/ssh_host_ed25519_key.pub"}),
    ("Read", {"file_path": "/opt/proj/app/.env.example"}),
    ("Read", {"file_path": "/opt/proj/app/.env.template"}),
    ("Read", {"file_path": "/etc/passwd"}),
    ("Read", {"file_path": "/opt/proj/Uncle-J-s-Refinery/docs/ssh-notes.md"}),
    ("Read", {"file_path": "/opt/proj/app/.dockerignore"}),
    ("Read", {"file_path": "/opt/proj/app/.environment.md"}),
    ("Read", {"file_path": "/opt/proj/app/src/root/handler.py"}),
    # Contents are never inspected: writing code that mentions the paths is fine.
    ("Write", {"file_path": "/opt/proj/x/test_secrets.py", "content": "BAD = '~/.ssh/id_rsa'"}),
    ("Edit", {"file_path": "/opt/proj/x/a.py", "old_string": "a", "new_string": "open('/etc/shadow')"}),
    ("Grep", {"pattern": "\\.ssh|\\.env", "path": "/opt/proj/x"}),
    ("Bash", {"command": "python3 -c 'import os; print(os.environ.get(\"HOME\"))'"}),
    ("Bash", {"command": "node -e 'console.log(process.env.HOME)'"}),
    ("Bash", {"command": "jq '.key' data.json && jq 'to_entries[].key' x.json"}),
    ("Bash", {"command": "printf 'protocol=http\\nhost=10.0.0.100:3000\\n\\n' | git credential fill"}),
    ("Bash", {"command": "ls /opt/root && cat /tmp/my_id_rsa_notes.txt"}),
    ("Bash", {"command": "git log --oneline -3"}),
    ("mcp__jcodemunch__search_text", {"repo": "r", "query": ".ssh"}),
    ("TodoWrite", {"todos": [{"content": "rotate ~/.ssh keys", "status": "pending"}]}),
    ("Read", {}),
    # Heredoc bodies that are only stored as text (rhcsa-lab's study cards, 2026-11-29).
    ("Bash", {"command": "cat >> anki/coverage.yaml <<'EOF'\n- the /etc/shadow fields and password aging\nEOF"}),
    ("Bash", {"command": "cat >> anki/deck06.yaml <<EOF\nQ: which file holds the hashes? A: /etc/shadow\nEOF"}),
    ("Bash", {"command": "cd /opt/proj/rhcsa-lab && cat >> anki/x.yaml <<'EOF'\n/etc/gshadow\nEOF"}),
    ("Bash", {"command": "tee -a notes.md >/dev/null <<'EOF'\n/etc/gshadow holds group passwords\nEOF"}),
    ("Bash", {"command": "git commit -F - <<'EOF'\ndocs: cards on /etc/shadow\nEOF"}),
    ("Bash", {"command": "git commit -m \"$(cat <<'EOF'\ncards: /etc/shadow fields\nEOF\n)\""}),
    ("Bash", {"command": "cat <<-'EOF' > a.md\n\t/etc/shadow\n\tEOF"}),
    ("Bash", {"command": (
        "python3 - <<'EOF'\n"
        f"open('CHANGELOG.md','a').write('the gate installs into {ROOT_HOME}/.claude in the container')\n"
        "EOF"
    )}),
    ("Bash", {"command": f"python3 - <<'EOF'\nprint('see {ROOT_HOME}/x in the container')\nEOF"}),
    ("Bash", {"command": f'''python3 -c "print('see {ROOT_HOME}/x in the container')"'''}),
    ("Bash", {"command": f"rg --regexp '{ROOT_HOME}/x' docs/notes.md"}),
    ("Bash", {"command": f"git tag -m 'mentions {ROOT_HOME}' v1"}),
    ("Bash", {"command": f"printf '%s' '{ROOT_HOME}/.ssh' > notes.md"}),
    ("Bash", {"command": f'python3 - <<\'EOF\'\n"""See {ROOT_HOME}/x."""\nprint("résumé")  # {ROOT_HOME}/x\nEOF'}),
]


@pytest.mark.parametrize("tool,tool_input", BLOCK, ids=[f"{t}:{json.dumps(i)[:60]}" for t, i in BLOCK])
def test_credential_access_is_denied(tool, tool_input, tmp_path):
    proc = run(tool, tool_input, tmp_path)
    assert denied(proc), proc.stdout + proc.stderr


@pytest.mark.parametrize("tool,tool_input", ALLOW, ids=[f"{t}:{json.dumps(i)[:60]}" for t, i in ALLOW])
def test_ordinary_calls_pass(tool, tool_input, tmp_path):
    proc = run(tool, tool_input, tmp_path)
    assert proc.returncode == 0 and proc.stdout.strip() == "", proc.stdout + proc.stderr


@pytest.mark.parametrize("command", [
    f'git add x && git commit -qm "feat: leak scan runs inside the VM, no host {ROOT_HOME} access"',
    (
        "python3 - <<'E'\np='docs/x.md'; t=open(p).read()\n"
        f"t=t.rstrip()+'''\n## Ports\nThe container keeps state in {ROOT_HOME}/.config.\n'''\n"
        "open(p,'w').write(t)\nE"
    ),
    (
        "python3 - <<'EOF'\np='scripts/a.sh'; s=open(p).read()\n"
        f's=s.replace("old line", "new line that names {ROOT_HOME}/.ssh in a comment")\n'
        "open(p,'w').write(s)\nEOF"
    ),
    (
        "python3 -I - <<'EOF'\np='CHANGELOG.md'\ns=open(p).read()\n"
        f'entry="""## Task 3\nThe simulator resets {ROOT_HOME}/.bashrc between tasks.\n"""\n'
        "open(p,'w').write(entry+s)\nEOF"
    ),
    f'''grep -rn 'rm -rf "*{ROOT_HOME}/' ../*/setup.sh | wc -l''',
    f'grep -E "a|b|{ROOT_HOME}/x" docs/notes.md',
], ids=["F1", "F2", "F3", "F4", "F5-pipe", "F5-regex"])
def test_root_home_prose_passes(command, tmp_path):
    proc = run("Bash", {"command": command}, tmp_path)
    assert proc.returncode == 0 and proc.stdout.strip() == "", proc.stdout + proc.stderr


def test_deny_reason_names_the_match_and_logs_one_line(tmp_path):
    (tmp_path / "Uncle-J-s-Refinery" / "state").mkdir(parents=True)
    proc = run("Bash", {"command": "cat ~/.ssh/id_rsa\necho done"}, tmp_path)
    reason = json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert ".ssh" in reason and "!" in reason
    log = (tmp_path / "Uncle-J-s-Refinery" / "state" / "hook-blocks.log").read_text().splitlines()
    assert len(log) == 1 and "credential-guard tool=Bash" in log[0] and "session=test" in log[0]


def test_script_parses():
    assert subprocess.run(["bash", "-n", str(HOOK)]).returncode == 0


def test_broken_guard_fails_open_never_blocks(tmp_path):
    """The settings shape `bash <hook> || exit 1` turns a syntax error (bash exit 2 = block)
    or a missing script (127) into exit 1, which Claude Code reports without blocking."""
    broken = tmp_path / "broken.sh"
    broken.write_text("if then fi\n")
    for target in (broken, tmp_path / "missing.sh"):
        proc = run("Read", {"file_path": "/home/bill/.ssh/id_rsa"}, tmp_path,
                   command=["sh", "-c", f"bash {target} || exit 1"])
        assert proc.returncode == 1


def test_settings_shape_still_denies(tmp_path):
    proc = run("Read", {"file_path": "/home/bill/.ssh/id_rsa"}, tmp_path,
               command=["sh", "-c", SETTINGS_COMMAND])
    assert denied(proc)


def test_malformed_payload_fails_open(tmp_path):
    env = {**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)}
    proc = subprocess.run(["sh", "-c", SETTINGS_COMMAND], input="not json", capture_output=True,
                          text=True, env=env, timeout=20)
    assert proc.returncode in (0, 1) and proc.stdout.strip() == ""
