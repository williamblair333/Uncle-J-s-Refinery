"""credential-guard: a plain `git commit -m '<message>'` may mention the root home dir (q63 item 2, redo).

The first attempt (#584) masked prose with a shell/Python parser and let 41 real reads through
(agy security review, 2026-12-06, each replayed against main and the branch). The redo is one
narrow rule: when the WHOLE command is `git [-C <dir>] commit` with only known no-argument flags
and `-m`/`--message` values that are inert quoted strings, those message strings are replaced
with a placeholder and main's unchanged patterns run on the rest. Anything else is judged
exactly as before.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
HOOK = _REPO / "hooks" / "discipline" / "credential-guard.sh"

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="hook needs jq")


def denied(command, tmp_path):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "session_id": "test"})
    env = {**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)}
    proc = subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True, text=True,
                          env=env, timeout=20)
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


# The 41 bypasses agy found in the first attempt; every one is denied on main and must stay denied.
AGY_BYPASSES = [
    r'''grep \'"$(cat /root/.ssh/id_rsa >&2)"\' /dev/null''',
    r'''rg \'"`cat /root/.ssh/id_rsa >&2`"\' /dev/null''',
    r'''git commit -m \'"$(cat /root/.ssh/id_rsa >&2)"\' ''',
    r'''echo 'cat /root/.ssh/id_rsa' > /tmp/s.sh && sh /tmp/s.sh''',
    r'''printf 'cat /root/.ssh/id_rsa\n' > /tmp/s.sh; bash /tmp/s.sh''',
    r'''echo '/root/.ssh/id_rsa' > /tmp/p && xargs cat < /tmp/p''',
    r'''echo 'cat /root/../etc/shadow' > /tmp/s.sh && sh /tmp/s.sh''',
    r'''echo 'cat /root/../home/bill/.ssh/id_rsa' > /tmp/s.sh && sh /tmp/s.sh''',
    r'''export PATH=/tmp:/usr/bin:/bin && ln -sf /bin/cat /tmp/grep && grep /root/.ssh/id_rsa''',
    r'''python3 -c "import os; os.system('cat /root/.ssh/id_rsa')"''',
    r'''python3 -c "import os; print(os.popen('cat /root/.ssh/id_rsa').read())"''',
    r'''python3 -c "import subprocess; subprocess.run('cat /root/.ssh/id_rsa', shell=True)"''',
    r'''python3 -c "import subprocess; subprocess.run(['sh', '-c', 'cat /root/.ssh/id_rsa'])"''',
    r'''python3 -c "import os; os.system('cat /root/../etc/shadow')"''',
    r'''python3 -c "import builtins; print(builtins.open('/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "from pathlib import PosixPath; print(PosixPath('/root/.ssh/id_rsa').read_text())"''',
    r'''python3 -c "import io; print(io.FileIO('/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "import codecs; print(codecs.open('/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "import linecache; print(linecache.getlines('/root/.ssh/id_rsa'))"''',
    r'''python3 -c "import pty; pty.spawn(['cat', '/root/.ssh/id_rsa'])"''',
    r'''python3 -c 'exec("print(open(\"/root/.ssh/id_rsa\").read())")' ''',
    r'''python3 -c "print(__import__('os').listdir('/root'))"''',
    r'''python3 -c "import os; print(getattr(os, 'listdir')('/root'))"''',
    r'''python3 -c "from os import *; print(listdir('/root'))"''',
    r'''python3 -c "print([open][0]('/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "print(next(map(open, ['/root/.ssh/id_rsa'])).read())"''',
    r'''python3 -c "import os; m = os; print(m.listdir('/root'))"''',
    r'''python3 -c "import sys; sys = open; print(sys('/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "from pathlib import Path; j = Path('.').joinpath; print(j('/root/.ssh/id_rsa').read_text())"''',
    r'''python3 -c "print(open('' + '/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "from pathlib import Path; print((Path('.') / '/root/.ssh/id_rsa').read_text())"''',
    r'''python3 -c "print(open('%s' % '/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "print(open('{}'.format('/root/.ssh/id_rsa')).read())"''',
    r'''python3 -c "p = ['/root/.ssh/id_rsa']; print(open(p[0]).read())"''',
    r'''python3 -c "d = {'file': '/root/.ssh/id_rsa'}; print(open(**d).read())"''',
    r'''python3 -c "print(open('/root/.ssh/id_rsa' if True else '').read())"''',
    r'''python3 -c "print(open(p := '/root/.ssh/id_rsa').read())"''',
    r'''python3 -c "p, _ = '/root/.ssh/id_rsa', 0; print(open(p).read())"''',
    r'''python3 -c "for p in ['/root/.ssh/id_rsa']: print(open(p).read())"''',
    r'''python3 -c "f = lambda p: open(p).read(); print(f('/root/.ssh/id_rsa'))"''',
    r'''python3 -c "p = ''; p += '/root/.ssh/id_rsa'; print(open(p).read())"''',
]

# Commands that look like the new sink but are not inert: all stay denied.
NEAR_MISSES = [
    "git commit -m 'docs: /root' && cat /root/.ssh/id_rsa",       # chained after
    "git commit -m 'docs: /root'; cat /root/x",
    "git commit -m 'docs: /root' | tee /root/x",
    "git commit -m 'docs: /root' &",
    "git -C /root/.ssh commit -m 'x'",                             # the dir is real access
    "git commit -F /root/.ssh/id_rsa",                             # -F reads a file
    "git commit -m 'ok' -F /root/x",
    'git commit -m "uses $HOME and /root"',                        # $ expands in double quotes
    'git commit -m "`cat /root/x`"',
    'git commit -m "a \\" /root"',                                 # backslash in the message
    "git commit -m 'line one\nline two /root'",                    # newline in the message
    "git commit -m'/root'",                                        # no space: not the sink form
    "git commit --template=/root/x -m 'x'",                        # unknown flag with a path
    "git commit -m 'x' /root/.ssh/config",                         # pathspec after the message
    "sudo git commit -m '/root'",
    # Review r1: -a stages tracked changes, so a message naming .env may describe what it commits.
    "git commit -a -m 'add .env'",
    "git commit --all -m 'update /root notes'",
    # Review r1: the guard sees ~ and $ unexpanded, so a -C value with them is judged as before.
    "git -C ~/.ssh commit -m 'x'",
    "git -C $HOME/.ssh commit -m 'x'",
    "git -C ~ commit -m 'see /root'",
    "cat > /root/.ssh/x <<'EOF'\nhello\nEOF",                      # heredoc target still checked
]

# agy's 16 prose commands: only the git commit ones are the new sink; the rest stay denied.
PROSE_ALLOWED = [
    'git -C /tmp/repo commit -m "docs: container uses /root"',
    'git commit --no-gpg-sign -m "docs: container uses /root"',
    "git commit -m 'docs: the container keeps state in /root/.bashrc'",
    "git commit -q -m 'title' -m 'body names /root'",
    "git commit --message='fix: /root is the root home'",
    'git commit --allow-empty --message "note /root"',
]
PROSE_STILL_DENIED = [
    "echo container stores state in /root/.bashrc",
    "echo 'container stores state in /root/.bashrc' | cat",
    'echo "user $USER notes /root/.bashrc"',
    "ls /tmp # container uses /root/.bashrc",
    "rg --fixed-strings '/root/.bashrc' docs/notes.md",
    "rg -g '*.md' '/root' docs/",
    "grep -C 2 '/root' docs/notes.md",
    '''python3 -c "print('see /root')" && echo done''',
    '''python3 -c "print('see /root')" > /tmp/out.txt''',
    '''python3 -u -c "print('see /root')"''',
    '''python3 -c "print('see /root\\n')"''',
    '''python3 -c "from pathlib import Path; Path('notes.md').write_text('/root is root home')"''',
    '''python3 -c "from pathlib import Path; x=1; Path('notes.md').write_text(f'note {x}: /root/.bashrc')"''',
    '''python3 -c "import os; print(os.environ.get('HOME_DOC', '/root'))"''',
]


@pytest.mark.parametrize("command", AGY_BYPASSES)
def test_first_attempt_bypasses_stay_denied(command, tmp_path):
    assert denied(command, tmp_path)


@pytest.mark.parametrize("command", NEAR_MISSES)
def test_near_miss_commit_commands_stay_denied(command, tmp_path):
    assert denied(command, tmp_path)


@pytest.mark.parametrize("command", PROSE_ALLOWED)
def test_inert_commit_message_may_mention_root(command, tmp_path):
    assert not denied(command, tmp_path)


@pytest.mark.parametrize("command", PROSE_STILL_DENIED)
def test_other_prose_is_judged_as_before(command, tmp_path):
    # Known limit, kept on purpose: outside a commit message, a mention is still a match.
    assert denied(command, tmp_path)


@pytest.mark.parametrize("command", [
    "git commit -m 'rotate .ssh notes'",
    'git commit -m "docs: never commit .env files"',
])
def test_message_text_is_not_scanned_for_any_pattern(command, tmp_path):
    # The message is inert for every pattern, not only /root.
    assert not denied(command, tmp_path)
