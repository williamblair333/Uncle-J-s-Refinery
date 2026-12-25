"""Regression tests for past incidents, round 7. Seen to fail with its fix undone (2026-12-25)."""
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _stub(bin_dir, name, body):
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


# HANDOFF: "2026-07-31 (session 5) — fix(auto-maintain): I misdiagnosed this yesterday"
# Cause: a uv cache schema error on pysqlite3 was misdiagnosed as a platform wheel bug; run_upgrade() now clears
# the cache and retries once on that signature.
def test_auto_maintain_run_upgrade_retries_on_uv_cache_deserialize_error(tmp_path):
    run_root = tmp_path / "repo"
    run_root.mkdir()
    log = tmp_path / "auto-maintain.log"
    state = tmp_path / "uv-state"
    fake_bin = tmp_path / "bin"

    _stub(
        fake_bin,
        "uv",
        'case "$1 $2" in\n'
        '  "lock ")\n'
        '    if [ ! -f "$UV_STATE.cleaned" ]; then\n'
        '      echo "× Failed to read \\`pysqlite3 @ file:///tmp/pysqlite3-0.5.4-cp313-cp313-linux_x86_64.whl\\`" >&2\n'
        '      echo "├─▶ Failed to deserialize cache entry" >&2\n'
        '      echo "╰─▶ array had incorrect length, expected 4" >&2\n'
        '      exit 2\n'
        '    fi\n'
        '    echo "locked" >> "$UV_STATE.calls"\n'
        '    exit 0\n'
        '    ;;\n'
        '  "cache clean")\n'
        '    : > "$UV_STATE.cleaned"\n'
        '    echo "cache clean" >> "$UV_STATE.calls"\n'
        '    exit 0\n'
        '    ;;\n'
        '  "sync --inexact")\n'
        '    echo "synced" >> "$UV_STATE.calls"\n'
        '    exit 0\n'
        '    ;;\n'
        'esac\n'
        'exit 1\n',
    )

    am_text = (REPO / "scripts/auto-maintain.sh").read_text(encoding="utf-8")
    run_upgrade_fn = _bash_function(am_text, "run_upgrade")
    script = (
        f'RUN_ROOT="{run_root}"\n'
        f'PR_ONLY=0\n'
        f'UPGRADE_FLAGS=""\n'
        f'LOG="{log}"\n'
        'clone_post_gate() { :; }\n'
        'warn() { echo "WARN: $*"; }\n'
        'info() { echo "INFO: $*"; }\n'
        f'{run_upgrade_fn}'
        'run_upgrade\n'
    )
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "UV_STATE": str(state),
    }
    res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=15)
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert (state.parent / f"{state.name}.cleaned").exists()
    assert "WARN: uv cache entry unreadable" in res.stdout
    assert "INFO: Retry after cache clean succeeded." in res.stdout
    assert (state.parent / f"{state.name}.calls").read_text(encoding="utf-8").splitlines() == [
        "cache clean",
        "locked",
        "synced",
    ]
