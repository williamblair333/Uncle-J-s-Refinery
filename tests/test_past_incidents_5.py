"""Regression checks for five more past incidents."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _stub(bin_dir, name, body):
    bin_dir.mkdir(exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _read(path):
    return (REPO / path).read_text(encoding="utf-8")


def run_session_notify(script_text, tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "lib").symlink_to(REPO / "lib", target_is_directory=True)
    script = root / "scripts" / "session-notify.sh"
    script.write_text(script_text, encoding="utf-8")
    fake = tmp_path / "bin"
    calls = tmp_path / "curl_calls"
    _stub(fake, "curl", 'echo "$*" >> "$CURL_LOG"\n')
    env = {
        "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
        "CURL_LOG": str(calls),
        "TELEGRAM_BOT_TOKEN": "123:test",
        "TELEGRAM_CHAT_ID": "456",
    }
    res = subprocess.run(
        ["bash", str(script)],
        input=json.dumps({"session_id": "abc12345"}),
        capture_output=True, text=True, env=env, timeout=15,
    )
    assert res.returncode == 0, res.stderr
    return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def test_session_notify_skips_without_opt_in_env(tmp_path):
    """HANDOFF: What happened (2026-05-15 → 2026-05-20).

    Fix commit: 8ce0833. Verified red on 8ce0833^:scripts/session-notify.sh.
    """
    calls = run_session_notify(_read("scripts/session-notify.sh"), tmp_path)
    assert calls == [], calls


def run_telegram_rate_limit_poll(script_text, tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "lib").symlink_to(REPO / "scripts/lib", target_is_directory=True)
    script = scripts / "telegram-gateway-poll.sh"
    script.write_text(script_text, encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    now = time.time()
    (state / "telegram-gateway-ratelimit.json").write_text(
        json.dumps({"456": {"timestamps": [now - i for i in range(20)]}}),
        encoding="utf-8",
    )
    response = tmp_path / "getUpdates.json"
    response.write_text(json.dumps({"ok": True, "result": [
        {"update_id": 10, "message": {"message_id": 1, "chat": {"id": 456}, "date": int(now), "text": "hello"}},
        {"update_id": 11, "message": {"message_id": 2, "chat": {"id": 456}, "date": int(now), "text": "world"}},
    ]}), encoding="utf-8")
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=123:test\nTELEGRAM_CHAT_ID=456\n", encoding="utf-8")
    fake = tmp_path / "bin"
    sends = tmp_path / "sends"
    _stub(fake, "curl",
          'case "$*" in\n'
          '  *getUpdates*) cat "$POLL_RESPONSE";;\n'
          '  *"-K -"*) case "$(cat)" in *getUpdates*) cat "$POLL_RESPONSE";; *) exit 1;; esac;;\n'
          '  *) exit 1;;\n'
          'esac\nprintf "\\n200"\n')
    py_dir = tmp_path / "py"
    py_dir.mkdir()
    (py_dir / "sitecustomize.py").write_text(
        "import io, os, urllib.request\n"
        "def _fake_urlopen(req, *args, **kwargs):\n"
        "    url = getattr(req, 'full_url', str(req))\n"
        "    if 'sendMessage' in url:\n"
        "        with open(os.environ['SEND_LOG'], 'a', encoding='utf-8') as f:\n"
        "            f.write((req.data or b'').decode('utf-8') + '\\n')\n"
        "        response = io.BytesIO(b'{\"ok\":true}')\n"
        "        response.status = 200\n"
        "        return response\n"
        "    raise RuntimeError(f'unexpected urlopen: {url}')\n"
        "urllib.request.urlopen = _fake_urlopen\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(py_dir),
        "POLL_RESPONSE": str(response),
        "SEND_LOG": str(sends),
        "QF_TELEGRAM_GATEWAY_POLL_ROOT": str(tmp_path),
    }
    res = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, env=env, input="",
        capture_output=True, text=True, timeout=15,
    )
    assert res.returncode == 0, res.stderr
    return sends.read_text(encoding="utf-8").splitlines() if sends.exists() else []


def test_telegram_gateway_notifies_once_per_rate_limit_poll(tmp_path):
    """HANDOFF: What happened (2026-05-15 → 2026-05-20).

    Fix commit: 176d675. Verified red on 176d675^:scripts/telegram-gateway-poll.sh.
    """
    sent = run_telegram_rate_limit_poll(_read("scripts/telegram-gateway-poll.sh"), tmp_path)
    assert len(sent) == 1, sent


def run_post_merge_hook(script_text, tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    hook = repo / ".git" / "hooks" / "post-merge"
    hook.write_text(script_text, encoding="utf-8")
    hook.chmod(0o755)
    res = subprocess.run(["bash", str(hook)], cwd=repo, capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stderr
    return repo


def test_post_merge_hook_writes_state_inside_checkout_not_git_dir(tmp_path):
    """HANDOFF: 2026-06-16 — fix(post-merge-hook): PROJ_ROOT depth off-by-one (introduced in PR #78).

    Fix commit: 6cbb0a5. Verified red on 6cbb0a5^:scripts/post-merge-hook.sh.
    """
    repo = run_post_merge_hook(_read("scripts/post-merge-hook.sh"), tmp_path)
    assert (repo / "state" / "post-merge.log").exists()
    assert not (repo / ".git" / "state" / "post-merge.log").exists()


def test_session_stats_respects_langfuse_page_limit(tmp_path):
    """Langfuse rejected the weekly stats request for 500 traces.

    Fix commit: 277a96c. Verified red on 277a96c^:features/session-stats/stats.sh.
    """
    path = "features/session-stats/stats.sh"
    script = tmp_path / path
    script.parent.mkdir(parents=True)
    script.write_text(_read(path), encoding="utf-8")
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)

    fake = tmp_path / "bin"
    _stub(fake, "curl", """case "$*" in
    *limit=500*) echo 'Langfuse rejected limit=500 (maximum 100)' >&2; exit 22 ;;
    *) echo 'Unexpected curl request' >&2; exit 1 ;;
esac
""")
    (tmp_path / "sitecustomize.py").write_text(
        """import io
import json
import urllib.parse
import urllib.request

def fake_urlopen(request, **kwargs):
    url = urllib.parse.urlsplit(request.full_url)
    assert url.path == "/api/public/traces", url
    query = urllib.parse.parse_qs(url.query)
    assert 1 <= int(query["limit"][0]) <= 100, query
    page = int(query["page"][0])
    assert page in (1, 2), query
    return io.BytesIO(json.dumps({
        "meta": {"totalPages": 2},
        "data": [{
            "timestamp": "2026-10-18T10:00:00Z",
            "metadata": {"project": "refinery"},
            "observations": [f"observation-{page}"],
        }],
    }).encode())

urllib.request.urlopen = fake_urlopen
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=15,
        env={
            "HOME": str(tmp_path),
            "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
            "PYTHONPATH": str(tmp_path),
            "LANGFUSE_HOST": "https://langfuse.invalid",
            "LANGFUSE_PUBLIC_KEY": "test-public",
            "LANGFUSE_SECRET_KEY": "test-secret",
        },
    )
    assert result.returncode == 0, (result.returncode, result.stderr)
    assert "| 2026-10-18 | refinery | 2 | 2 |" in result.stdout


def test_project_session_hooks_use_linux_commands():
    """Shared Windows settings stopped Linux session hooks from starting.

    Fix commit: 1606d64. Verified red on 1606d64^:.claude/settings.json.
    """
    hooks = json.loads(_read(".claude/settings.json"))["hooks"]
    for event, action in (("SessionStart", "link"), ("Stop", "unlink")):
        commands = [hook["command"] for group in hooks[event] for hook in group["hooks"]]
        assert all("bash.exe" not in command.lower() for command in commands), commands
        assert any(
            f'bash "$CLAUDE_PROJECT_DIR/scripts/skill-link.sh" {action}' in command
            for command in commands
        ), commands
