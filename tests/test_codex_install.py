import json
import os
import shlex
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FEATURE = ROOT / "features" / "codex"


def install(home, *args):
    subprocess.run(
        ["bash", str(FEATURE / "install.sh"), *map(str, args)],
        env={**os.environ, "CODEX_HOME": str(home)}, check=True,
    )


@pytest.fixture
def configured(tmp_path):
    home = tmp_path / "codex home"
    home.mkdir()
    source = tmp_path / "claude-code-mcp.json"
    source.write_text(json.dumps({"mcpServers": {
        "jcodemunch": {"command": "/stack/.venv/bin/jcodemunch-mcp", "args": ["a", "b"],
                      "env": {"EXAMPLE": "quoted \"value\""}},
    }}))
    return home, source


@pytest.mark.parametrize("value", [None, "", "codex home"])
def test_codex_home(tmp_path, configured, value):
    home, source = configured
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("CODEX_HOME", None)
    if value is not None:
        env["CODEX_HOME"] = str(home) if value else ""
    default = tmp_path / ".codex"
    target = home if value else default
    notice = f"codex-install: CODEX_HOME not set, using {default}"
    for args in (["--source", str(source)], ["--uninstall"]):
        result = subprocess.run(
            ["bash", str(FEATURE / "install.sh"), *args],
            env=env, check=True, capture_output=True, text=True,
        )
        assert result.stdout.splitlines().count(notice) == (0 if value else 1)
        if args[0] == "--source":
            for name in ("config.toml", "hooks.json", "AGENTS.md"):
                assert (target / name).is_file()
        else:
            assert not (target / "AGENTS.md").exists()
        if value:
            assert not default.exists()


def test_config_merge_and_idempotence(configured):
    home, source = configured
    config = home / "config.toml"
    unrelated = (b'# keep spacing\r\nmodel  = "example"\r\n'
                 b'[sandbox_workspace_write]\r\nnetwork_access = false\r\n'
                 b'[mcp_servers.foreign]\r\ncommand = "other"')
    config.write_bytes(unrelated)
    agents = home / "AGENTS.md"
    agents.write_bytes(b"Earlier user policy\n")
    install(home, "--source", source)
    merged = config.read_bytes()
    assert merged.startswith(unrelated)
    assert (home / "config.toml.bak").read_bytes() == unrelated
    data = tomllib.loads(merged.decode())
    assert data["sandbox_workspace_write"]["network_access"] is False
    assert data["mcp_servers"]["foreign"] == {"command": "other"}
    assert data["mcp_servers"]["jcodemunch"] == {
        "command": "/stack/.venv/bin/jcodemunch-mcp", "args": ["a", "b"],
        "env": {"EXAMPLE": 'quoted "value"'},
    }
    assert data["mcp_servers"]["delegate"]["command"] == "/stack/.venv/bin/python"
    assert data["mcp_servers"]["delegate"]["args"][0].endswith("/scripts/delegate/server.py")
    assert agents.read_bytes() == (FEATURE / "AGENTS.md").read_bytes()
    assert len(agents.read_text()) < 3000
    install(home, "--source", source)
    assert config.read_bytes() == merged
    assert (home / "config.toml.bak").read_bytes() == unrelated
    install(home, "--uninstall")
    assert config.read_bytes() == unrelated
    assert agents.read_bytes() == b"Earlier user policy\n"


CODEX_WRITTEN = (b'[mcp_servers."jcodemunch".tools.register_edit]\napproval_mode = "approve"\n\n'
                 b'[[mcp_servers."jcodemunch".rules]]\nenabled = true\n\n'
                 b'[hooks.state]\n\n[hooks.state."/h/hooks.json:pre_tool_use:0:0"]\n'
                 b'trusted_hash = "sha256:abc"\n\n'
                 # Lines starting with "[" inside a value are not table headers.
                 b'[custom]\ndescription = """\n[example]\n"""\nmatrix = [\n  [1, 2],\n[3, 4],\n]\n\n'
                 b'[[custom.list]]\nx = 1\n\n'
                 # A server the source doesn't manage (e.g. `codex mcp add`) is the user's.
                 b'[mcp_servers.personal]\ncommand = "mine"\n')
FOREIGN = CODEX_WRITTEN[CODEX_WRITTEN.index(b"[hooks.state]"):]


def test_config_moves_codex_tables_out_of_block(configured):
    """Codex inserts its own tables before "# END" (12-16: [hooks.state] stopped the
    installer). Foreign tables move out unchanged; tool approvals stay with their server."""
    home, source = configured
    config = home / "config.toml"
    unrelated = b'model = "example"\n'
    config.write_bytes(unrelated)
    install(home, "--source", source)
    end = b"# END Refinery managed MCP servers\n"
    config.write_bytes(config.read_bytes().replace(end, CODEX_WRITTEN + end))
    before = tomllib.loads(config.read_text())
    install(home, "--source", source)
    moved = config.read_bytes()
    assert moved.startswith(unrelated)
    assert moved.endswith(end + b"\n" + FOREIGN)
    assert tomllib.loads(moved.decode()) == before
    install(home, "--source", source)
    assert config.read_bytes() == moved
    install(home, "--uninstall")
    assert config.read_bytes() == unrelated + b"\n" + FOREIGN
    assert tomllib.loads(config.read_text())["mcp_servers"] == {"personal": {"command": "mine"}}


@pytest.mark.parametrize("marker,inside", [
    (b"# BEGIN Refinery managed MCP servers\n", b'model = "late"\n'),
    (b"# BEGIN Refinery managed MCP servers\n", b'[x\n'),
    # Keys after "# END" belong to the block's last table, which is regenerated.
    (b"# END Refinery managed MCP servers\n", b'enabled = false\n'),
])
def test_config_refuses_unsplittable_block(configured, marker, inside):
    home, source = configured
    config = home / "config.toml"
    config.write_bytes(b'model = "example"\n')
    install(home, "--source", source)
    broken = config.read_bytes().replace(marker, marker + inside)
    config.write_bytes(broken)
    result = subprocess.run(["bash", str(FEATURE / "install.sh"), "--source", str(source)],
                            env={**os.environ, "CODEX_HOME": str(home)},
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert config.read_bytes() == broken


def test_hooks_merge_keeps_foreign_hooks(configured):
    home, source = configured
    hooks = home / "hooks.json"
    foreign = {"matcher": "^(Bash|apply_patch)$",
               "hooks": [{"type": "command", "command": "/bin/true"}]}
    original = {"custom": True, "hooks": {"PreToolUse": [foreign], "Stop": [foreign]}}
    hooks.write_text(json.dumps(original))
    install(home, "--source", source)
    merged = hooks.read_bytes()
    data = json.loads(merged)
    assert data["custom"] is True
    assert data["hooks"]["Stop"] == [foreign]
    first, own = data["hooks"]["PreToolUse"]
    assert first == foreign
    assert own["matcher"] == "^(Bash|apply_patch)$"
    assert own["hooks"] == [{"type": "command", "timeout": 5,
                             "command": shlex.quote(str(home / "refinery-guard/codex_file_guard.py"))}]
    install(home, "--source", source)
    assert hooks.read_bytes() == merged
    install(home, "--uninstall")
    assert json.loads(hooks.read_bytes()) == original
    assert not (home / "refinery-guard").exists()


@pytest.mark.parametrize(
    "tool,command,cleared,reason",
    [
        ("Bash", "cat /fake/workspace/.env", False, "read_file"),
        ("apply_patch", "*** Add File: hooks/x.cfg\n+demo", False, "without clearance"),
        ("apply_patch", "*** Add File: hooks/x.cfg\n+demo", True, None),
        ("apply_patch", "*** Add File: plain.txt\n+demo", False, None),
        ("apply_patch", "*** Update File: plain.txt\n*** Move to: hooks/x.cfg",
         False, "without clearance"),
        ("Bash", "touch hooks/x.cfg", False, "without clearance"),
        ("Bash", "cat /opt/proj/gitea/runner-config.yaml", False, "read_file"),
        ("Bash", "cat /opt/proj/gitea/state-sibling/file", False, None),
        ("apply_patch", "*** Add File: /opt/proj/Uncle-J-s-Refinery/review/probe.txt\n+demo",
         False, "read_file"),
        ("Bash", "cat 'ordinary file.txt'|wc -l", False, None),
        ("Bash", "printf demo>'ordinary file.txt'", False, None),
        ("Bash", "cd nested && touch plain.txt", False, "directory changes"),
        ("Bash", "sed -Ei s/a/b/ hooks/x.cfg", False, "without clearance"),
        ("Bash", "sed --in-place s/a/b/ hooks/x.cfg", False, "without clearance"),
        ("Bash", "perl -i hooks/x.cfg", False, "without clearance"),
        ("Bash", "printf demo|tee hooks/x.cfg", False, "without clearance"),
        ("Bash", "true;rm hooks/x.cfg", False, "without clearance"),
        ("Bash", "git apply submitted.patch", False, "cannot be inspected"),
        ("Bash", "patch -p1", False, "cannot be inspected"),
        ("Bash", "sh -c 'echo hello'", False, "cannot be inspected"),
        ("Bash", "rm -r {guard_dir}", False, "write_file"),
        ("Bash", "builtin cd nested && touch plain.txt", False, "directory changes"),
        ("Bash", "env sed -Ei s/a/b/ hooks/x.cfg", False, "without clearance"),
        ("Bash", "env perl -i hooks/x.cfg", False, "without clearance"),
        ("Bash", "EXAMPLE=1 sh -c 'echo hello'", False, "cannot be inspected"),
        ("Bash", "python3.12 -Bc 'print(1)'", False, "cannot be inspected"),
        ("Bash", "node --eval 'console.log(1)'", False, "cannot be inspected"),
        ("Bash", "custom-tool hooks/x.cfg", False, "read-only allowlist"),
        ("Bash", "cat hooks/x.cfg|custom-tool", False, "read-only allowlist"),
        ("Bash", "cat hooks/x.cfg > plain.txt", False, "without clearance"),
        ("Bash", "cat hooks/x.cfg", False, None),
        ("Bash", "git diff -- hooks/", False, None),
        ("Bash", "rg pattern hooks/", False, None),
        ("Bash", "cat hooks/x.cfg|wc -l", False, None),
        ("Bash", "env -i cat hooks/x.cfg", False, "unrecognized wrapper"),
        ("Bash", "command -p cd nested && touch plain.txt", False, "unrecognized wrapper"),
        ("Bash", "timeout -k 1 10 cat hooks/x.cfg", False, "unrecognized wrapper"),
        ("Bash", "python3 -B state/agent-chat/parity/check_source.py lookup", False, None),
        ("Bash", "python3 state/agent-chat/chat.py who", False, None),
        ("Bash", "python3 state/agent-chat/chat.py hooks/x.cfg", False, "without clearance"),
        ("Bash", "python3 hooks/demo.py hooks/demo.py", False, "without clearance"),
        ("Bash", "touch hooks/x.cfg", True, None),
        ("Bash", "rm -r {guard_dir}", True, "write_file"),
        ("Bash", "ls -la hooks/", False, None),
        ("Bash", "grep -rn pat hooks/", False, None),
        ("Bash", "git log -n 5 -- hooks/", False, None),
        ("Bash", "git diff --name-only -- features/", False, None),
        ("Bash", "git diff --check", False, None),
        ("Bash", "git blame hooks/x.cfg", False, None),
        ("Bash", "git ls-files hooks/", False, None),
        ("Bash", "rg -A 1 -B 1 -C 1 -m 1 -g '*.cfg' pat hooks/", False, None),
        ("Bash", "rg --files hooks/", False, None),
        ("Bash", "sed -n '1,20p' AGENTS.md", False, None),
        ("Bash", "sed -n '1,5p' hooks/x.cfg", False, None),
        ("Bash", "sed -n 's/a/b/p' ordinary.txt", False, "cannot be inspected"),
        ("Bash", "sed -e 'p' ordinary.txt", False, "cannot be inspected"),
        ("Bash", "sed -i 's/a/b/' hooks/x.cfg", True, None),
        ("Bash", "awk '{ print }' ordinary.txt", False, "cannot be inspected"),
        ("Bash", "file hooks/x.cfg", False, None),
        ("Bash", "tree hooks/", False, None),
        ("Bash", "find hooks/ -type f", False, None),
        ("Bash", "wc -l < hooks/x.cfg", False, None),
        # What CODEX_READ_NOTE (scripts/delegate/server.py) tells a job. If one of these changes, change the note.
        ("Bash", "sed -n 1,400p hooks/x.cfg", False, None),
        ("Bash", "rg -n pat hooks/x.cfg", False, None),
        ("Bash", "sed -n '/^a/,/^b/p' hooks/x.cfg", False, "cannot be inspected"),
        ("Bash", "cat hooks/x.cfg\ncat hooks/y.cfg", False, "multiline"),
        ("Bash", "cat $(ls hooks)", False, "dynamic"),
        ("Bash", "cat hooks/x.cfg 2>/dev/null", False, "read-only allowlist"),
    ],
)
def test_installed_guard(configured, tmp_path, tool, command, cleared, reason):
    home, source = configured
    install(home, "--source", source)
    entry = json.loads((home / "hooks.json").read_bytes())["hooks"]["PreToolUse"][0]
    executable = shlex.split(entry["hooks"][0]["command"])
    command = command.replace("{guard_dir}", shlex.quote(str(Path(executable[0]).parent)))
    invocation = executable
    if cleared:
        # Exercise the actual token validator without writing a token outside the worktree.
        prefix = str(tmp_path / "premortem-cleared-")
        Path(prefix + "test-session").write_text(json.dumps({
            "status": "PRE-MORTEM-COMPLETE", "ts": int(time.time()),
        }))
        invocation = [sys.executable, "-B", "-c",
                      "import sys; sys.path.insert(0, sys.argv[1]); "
                      "import codex_file_guard as guard; "
                      "guard.policy.INTERACTIVE_TOKEN_PREFIX = sys.argv[2]; "
                      "sys.exit(guard.main())", str(Path(executable[0]).parent), prefix]
    if tool == "apply_patch":
        command = f"*** Begin Patch\n{command}\n*** End Patch\n"
    result = subprocess.run(invocation, input=json.dumps({
        "tool_name": tool, "tool_input": {"command": command},
        "cwd": str(tmp_path), "session_id": "test-session",
    }), text=True, capture_output=True)
    assert result.stdout == ""
    assert result.returncode == (2 if reason else 0)
    if reason:
        assert reason in result.stderr
    else:
        assert result.stderr == ""


@pytest.mark.parametrize("tool,command,root_is_cwd,reason", [
    ("apply_patch", "*** Add File: hooks/x.cfg\n+demo", True, None),
    ("apply_patch", "*** Add File: hooks/x.cfg\n+demo", False, "without clearance"),
    ("Bash", "touch hooks/x.cfg", True, "without clearance"),
])
def test_installed_guard_caller_clearance(configured, tmp_path, tool, command, root_is_cwd, reason):
    """BACKLOG 2b (12-16): the ask_codex(edits=True) clearance covers apply_patch inside its
    root only; shell writes to a surface still need an interactive token."""
    home, source = configured
    install(home, "--source", source)
    entry = json.loads((home / "hooks.json").read_bytes())["hooks"]["PreToolUse"][0]
    guard_dir = str(Path(shlex.split(entry["hooks"][0]["command"])[0]).parent)
    work = tmp_path / "work"
    work.mkdir()
    root = work if root_is_cwd else tmp_path / "elsewhere"
    root.mkdir(exist_ok=True)
    clear = tmp_path / "clear.json"
    clear.write_text(json.dumps({"status": "CALLER-CLEARED", "ts": int(time.time()), "root": str(root)}))
    invocation = [sys.executable, "-B", "-c",
                  "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                  "import codex_file_guard as guard; "
                  "guard.policy.INTERACTIVE_TOKEN_PREFIX = sys.argv[3]; "
                  "guard.policy.HEADLESS_TOKEN_PATH = Path(sys.argv[2]); "
                  "sys.exit(guard.main())", guard_dir, str(clear), str(tmp_path / "no-token-")]
    if tool == "apply_patch":
        command = f"*** Begin Patch\n{command}\n*** End Patch\n"
    result = subprocess.run(invocation, input=json.dumps({
        "tool_name": tool, "tool_input": {"command": command},
        "cwd": str(work), "session_id": "test-session",
    }), text=True, capture_output=True)
    assert result.returncode == (2 if reason else 0), result.stderr
    if reason:
        assert reason in result.stderr
