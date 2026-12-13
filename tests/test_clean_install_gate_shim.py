"""The clean-install gate's `claude` shim: `plugin install` registers the plugin in installed_plugins.json the way
the real CLI does, so install-reliability.sh's read-back sees it, and GATE_SHIM_PLUGIN_FAIL=1 makes it fail."""
import json
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATE = REPO / "scripts/clean-install-gate.sh"
READ_BACK = """(.plugins["superpowers@claude-plugins-official"] // []) | map(select(.scope == "user")) | length"""


def _shim(tmp_path):
    text = GATE.read_text(encoding="utf-8")
    body = re.search(r"<<'SHIM'\n(.*?)^SHIM\n", text, re.S | re.M).group(1)
    shim = tmp_path / "claude"
    shim.write_text(body)
    shim.chmod(0o755)
    return shim


def _run(tmp_path, *args, fail=False):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {**os.environ, "HOME": str(home), "GATE_DIR": str(tmp_path), "GATE_SHIM_PLUGIN_FAIL": "1" if fail else "0"}
    env.pop("CLAUDE_HOME", None)
    return subprocess.run([str(_shim(tmp_path)), *args], env=env, capture_output=True, text=True, timeout=30), home


def test_plugin_install_registers_in_the_real_shape(tmp_path):
    result, home = _run(tmp_path, "plugin", "install", "superpowers@claude-plugins-official", "--scope", "user")
    assert result.returncode == 0, result.stderr
    data = json.loads((home / ".claude/plugins/installed_plugins.json").read_text())
    assert data["version"] == 2
    [entry] = data["plugins"]["superpowers@claude-plugins-official"]
    assert set(entry) == {"scope", "installPath", "version", "installedAt", "lastUpdated"}
    assert entry["scope"] == "user"
    # install-reliability.sh reads it back with this jq filter (install-reliability.sh:606)
    jq = subprocess.run(["jq", "-r", READ_BACK, str(home / ".claude/plugins/installed_plugins.json")],
                        capture_output=True, text=True)
    assert jq.stdout.strip() == "1"
    assert "plugin install superpowers@claude-plugins-official --scope user" in (tmp_path / "claude-calls.log").read_text()


def test_a_second_plugin_keeps_the_first_and_reinstall_does_not_duplicate(tmp_path):
    _run(tmp_path, "plugin", "install", "superpowers@claude-plugins-official", "--scope", "user")
    _run(tmp_path, "plugin", "install", "ralph-loop@claude-code-plugins", "--scope", "user")
    _, home = _run(tmp_path, "plugin", "install", "superpowers@claude-plugins-official", "--scope", "user")
    plugins = json.loads((home / ".claude/plugins/installed_plugins.json").read_text())["plugins"]
    assert len(plugins["superpowers@claude-plugins-official"]) == 1
    assert len(plugins["ralph-loop@claude-code-plugins"]) == 1


def test_fail_switch_registers_nothing_and_exits_nonzero(tmp_path):
    result, home = _run(tmp_path, "plugin", "install", "superpowers@claude-plugins-official", "--scope", "user",
                        fail=True)
    assert result.returncode != 0
    assert not (home / ".claude/plugins/installed_plugins.json").exists()


def test_other_calls_only_record(tmp_path):
    result, home = _run(tmp_path, "mcp", "add", "-s", "user", "jcodemunch", "x")
    assert result.returncode == 0
    assert not (home / ".claude/plugins").exists()
    assert "mcp add -s user jcodemunch x" in (tmp_path / "claude-calls.log").read_text()


def test_gate_asserts_both_plugins_and_forwards_the_fail_switch():
    text = GATE.read_text(encoding="utf-8")
    assert "superpowers@claude-plugins-official ralph-loop@claude-code-plugins" in text
    assert '-e GATE_SHIM_PLUGIN_FAIL="${GATE_SHIM_PLUGIN_FAIL:-0}"' in text


def test_inside_takes_back_the_shared_uv_cache_before_install():
    """The host run chowns the uv cache back to the host user; the next run is root in the container, and git
    in uv's git cache then refuses the repo ("dubious ownership"), failing every run after the first (2026-12-11)."""
    inside = GATE.read_text(encoding="utf-8").split('if [[ "${1:-}" == "--inside" ]]; then', 1)[1]
    take = inside.index("chown -R 0:0 /root/.cache/uv")
    assert take < inside.index("./install.sh --non-interactive")
