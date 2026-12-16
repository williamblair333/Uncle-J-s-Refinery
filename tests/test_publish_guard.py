"""hooks/discipline/publish-guard.sh: agents can't publish or upload anatomy-lab material (QF Stage 3)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GUARD = REPO / "hooks" / "discipline" / "publish-guard.sh"
BASH = shutil.which("bash") or "/bin/bash"


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "anatomy-lab"
    (root / "figures" / "fig1").mkdir(parents=True)
    (root / "figures" / "fig1" / "sheet.pdf").write_text("x")
    (root / "vendor" / "anatomy" / "scripts").mkdir(parents=True)
    (root / "vendor" / "anatomy" / "scripts" / "publish.mjs").write_text("//")
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "notes.txt").write_text("x")
    return root, other


def run(lab, payload, path_env=None):
    root, _ = lab
    env = dict(os.environ, PUBLISH_GUARD_ROOTS=str(root),
               PUBLISH_GUARD_LOG=str(root.parent / "hook-blocks.log"))
    if path_env is not None:
        env["PATH"] = path_env
    return subprocess.run([BASH, str(GUARD)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=20)


def bash(lab, cmd, cwd):
    return run(lab, {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd),
                     "session_id": "t"})


def tool(lab, name, tool_input, cwd):
    return run(lab, {"tool_name": name, "tool_input": tool_input, "cwd": str(cwd), "session_id": "t"})


IN_LAB = [  # (command, run from the lab root)
    "node vendor/anatomy/scripts/publish.mjs figures/fig1",
    "cd vendor/anatomy && node scripts/publish.mjs x",
    "scp figures/fig1/sheet.pdf host:/tmp/",
    "scp -r figures user@example.com:incoming/",
    "rsync -av out/ backup:/srv/x",
    "rclone copy figures remote:bucket",
    "curl -T figures/fig1/sheet.pdf https://example.com/up",
    "curl -F file=@figures/fig1/sheet.pdf https://example.com/up",
    "curl -F 'file=<figures/fig1/sheet.pdf' https://example.com/up",
    "curl --data-binary @figures/fig1/sheet.pdf https://example.com/up",
    "curl -d@figures/fig1/sheet.pdf https://example.com/up",
    "cat figures/fig1/sheet.pdf | curl --data-binary @- https://example.com",
    "wget --post-file=figures/fig1/sheet.pdf https://example.com/up",
    "gh gist create figures/fig1/sheet.pdf",
    "timeout 30 scp figures/fig1/sheet.pdf h:/x",
    "FOO=1 sudo -u bill rsync -a figures h:/x",
    "python3 -c \"import urllib.request; urllib.request.urlopen('https://x', open('a').read())\"",
]

ALLOW_IN_LAB = [
    "just patent fig1",
    "node scripts/export-solids.mjs vendor/anatomy/examples/x/build.mjs out/x/solids.json",
    "rsync -a figures/ /tmp/backup/",
    "cp figures/fig1/sheet.pdf /tmp/",
    "curl -s http://127.0.0.1:8188/system_stats",
    "git status",
    "ls -la figures",
]


@pytest.mark.parametrize("cmd", IN_LAB)
def test_blocks_from_the_lab(lab, cmd):
    r = bash(lab, cmd, lab[0])
    assert r.returncode == 2, r.stderr
    assert "publish-guard" in r.stderr and "patentability" in r.stderr


@pytest.mark.parametrize("cmd", ALLOW_IN_LAB)
def test_allows_ordinary_lab_work(lab, cmd):
    r = bash(lab, cmd, lab[0])
    assert r.returncode == 0, r.stderr


def test_absolute_lab_path_blocks_from_anywhere(lab):
    root, other = lab
    for cmd in (f"scp {root}/figures/fig1/sheet.pdf h:/x",
                f"curl -F f=@{root}/figures/fig1/sheet.pdf https://x",
                f"node {root}/vendor/anatomy/scripts/publish.mjs a"):
        assert bash(lab, cmd, other).returncode == 2, cmd


def test_other_projects_are_untouched(lab):
    _, other = lab
    for cmd in ("scp notes.txt h:/x", "curl -F f=@notes.txt https://x",
                "node /somewhere/else/publish.mjs", "rsync -a . h:/x"):
        assert bash(lab, cmd, other).returncode == 0, cmd


def test_symlink_into_the_lab_is_followed(lab):
    root, other = lab
    (other / "link").symlink_to(root / "figures")
    assert bash(lab, "scp -r link h:/x", other).returncode == 2


@pytest.mark.parametrize("name", [
    "mcp__claude-artifacts__publish_version", "mcp__claude-artifacts__publish_files",
    "mcp__claude-artifacts__upload_asset", "mcp__claude-artifacts__some_new_write_tool",
    "mcp__claude_ai_Claude_Docs__create", "mcp__claude_ai_Google_Drive__create_file",
    "mcp__claude_ai_Gmail__send_message",
])
def test_publish_tools_blocked_from_the_lab(lab, name):
    assert tool(lab, name, {"content": "<!DOCTYPE html>"}, lab[0]).returncode == 2


def test_publish_tool_naming_a_lab_path_blocked_from_anywhere(lab):
    root, other = lab
    r = tool(lab, "mcp__claude-artifacts__publish_files",
             {"files": [{"as": "index.html", "path": f"{root}/figures/fig1/sheet.pdf"}]}, other)
    assert r.returncode == 2


def test_read_only_and_unrelated_tools_pass(lab):
    root, other = lab
    assert tool(lab, "mcp__claude-artifacts__read_artifact", {"slug": "x"}, root).returncode == 0
    assert tool(lab, "mcp__claude-artifacts__publish_version", {"content": "hi"}, other).returncode == 0
    assert tool(lab, "Read", {"file_path": f"{root}/figures/fig1/sheet.pdf"}, root).returncode == 0


def test_block_is_logged_on_one_line(lab):
    root, _ = lab
    bash(lab, "scp figures/fig1/sheet.pdf h:/x\nscp figures h:/y", root)
    lines = (root.parent / "hook-blocks.log").read_text().splitlines()
    assert len(lines) == 1 and " BLOCKED publish-guard " in lines[0] and "session=t" in lines[0]


def test_judge_crash_falls_back_to_regex(lab, tmp_path):
    """No python3 on PATH: the wrapper's bash regex still blocks, and still allows plain work."""
    root, other = lab
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for t in ("jq", "grep", "mktemp", "cat", "rm", "date", "tr", "head", "wc", "iconv", "find",
              "dirname", "readlink", "mkdir", "mv", "rmdir"):
        p = shutil.which(t)
        if p:
            (bindir / t).symlink_to(p)
    payload = {"tool_name": "Bash", "tool_input": {"command": "scp figures/fig1/sheet.pdf h:/x"},
               "cwd": str(root), "session_id": "t"}
    r = run(lab, payload, path_env=str(bindir))
    assert r.returncode == 2 and "regex fallback" in r.stderr
    payload["tool_input"]["command"] = "ls figures"
    assert run(lab, payload, path_env=str(bindir)).returncode == 0
    payload = {"tool_name": "mcp__claude-artifacts__publish_version", "tool_input": {"content": "x"},
               "cwd": str(root), "session_id": "t"}
    assert run(lab, payload, path_env=str(bindir)).returncode == 2
    payload["cwd"] = str(other)
    assert run(lab, payload, path_env=str(bindir)).returncode == 0


def test_install_wiring_is_idempotent(tmp_path):
    """The installer's publish-guard block adds one entry, and a second run adds none.
    The block lives in scripts/install-discipline-hooks.sh, which install-reliability.sh sources (q116)."""
    text = (REPO / "scripts/install-discipline-hooks.sh").read_text(encoding="utf-8")
    start = text.index("_pubguard_already=$(")
    end = text.index("\n", text.index('ok "publish-guard PreToolUse hook already wired')) + 1
    block = text[start:end] + "        fi\n"
    settings = tmp_path / "settings.json"
    settings.write_text('{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"x"}]}]}}')
    script = f'ok() {{ echo "ok: $*"; }}; warn() {{ echo "warn: $*"; }}; _settings={settings}\n{block}'
    for _ in range(2):
        r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=20)
        assert r.returncode == 0 and "warn" not in r.stdout, r.stdout + r.stderr
    entries = json.loads(settings.read_text())["hooks"]["PreToolUse"]
    cmds = [h["command"] for e in entries for h in e["hooks"]]
    assert cmds.count("bash ~/.claude/hooks/discipline/publish-guard.sh") == 1 and "x" in cmds
    guard = next(e for e in entries if "publish-guard" in e["hooks"][0]["command"])
    assert guard["matcher"] == "Bash|mcp__claude-artifacts__.*|mcp__claude_ai_.*"
