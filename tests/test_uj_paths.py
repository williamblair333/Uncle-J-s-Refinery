"""Tests for scripts/lib/uj_paths.sh and its wiring in cron scripts."""

import os
from pathlib import Path
import subprocess

import pytest

REPO = Path(__file__).resolve().parent.parent
UJ_PATHS = REPO / "scripts" / "lib" / "uj_paths.sh"
CRON_SCRIPTS = [
    REPO / "scripts" / "stack-alerts-send.sh",
    REPO / "scripts" / "stack-alerts-poll.sh",
    REPO / "features" / "dreaming" / "dream.sh",
]


def _run_uj_paths(root: Path, env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("UJ_STATE_DIR", "UJ_SECRETS_FILE")}
    env.update(env_overrides)
    # Paths go in as positional args so `$`, quotes and spaces stay literal.
    cmd = 'set -euo pipefail; source "$1"; uj_paths "$2"; printf "%s\\n%s\\n" "$UJ_STATE" "$UJ_SECRETS"'
    return subprocess.run(
        ["bash", "-c", cmd, "bash", str(UJ_PATHS), str(root)],
        env=env, capture_output=True, text=True,
    )


def test_defaults_when_unset(tmp_path):
    root = tmp_path / "re po $HOME \"q\""
    r = _run_uj_paths(root, {})
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [str(root / "state"), str(root / ".env")]


def test_overrides_when_absolute(tmp_path):
    root = tmp_path / "repo"
    state_dir = tmp_path / "custom-state"
    secrets_file = tmp_path / "custom-secrets.env"
    r = _run_uj_paths(
        root,
        {
            "UJ_STATE_DIR": str(state_dir),
            "UJ_SECRETS_FILE": str(secrets_file),
        },
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [str(state_dir), str(secrets_file)]


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("UJ_STATE_DIR", ""),
        ("UJ_SECRETS_FILE", ""),
        ("UJ_STATE_DIR", "relative/state"),
        ("UJ_SECRETS_FILE", "relative.env"),
        ("UJ_STATE_DIR", "./state"),
        ("UJ_SECRETS_FILE", "./.env"),
    ],
)
def test_invalid_overrides_fail(tmp_path, var, value):
    root = tmp_path / "repo"
    r = _run_uj_paths(root, {var: value})
    assert r.returncode != 0
    assert r.stderr.strip()


@pytest.mark.parametrize("script", CRON_SCRIPTS, ids=lambda p: p.name)
def test_cron_scripts_wire_uj_paths(script):
    text = script.read_text()
    assert "scripts/lib/uj_paths.sh" in text or "lib/uj_paths.sh" in text
    assert "uj_paths " in text
    old_literals = ['"$PROJ_ROOT/state', '"$STACK_ROOT/state', '"$PROJ_ROOT/.env"']
    if script.name == "dream.sh":
        # dream.sh keeps the legacy late "$STACK_ROOT/.env" lookup, but only on the unset branch.
        assert 'if [ -n "${UJ_SECRETS_FILE+x}" ]; then _dream_secrets="$UJ_SECRETS_OVERRIDE"; else _dream_secrets="$STACK_ROOT/.env"; fi' in text
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        assert code.count('"$STACK_ROOT/.env"') == 1
        assert "readonly UJ_SECRETS_OVERRIDE=" in text
    else:
        old_literals.append('"$STACK_ROOT/.env"')
    for old_literal in old_literals:
        assert old_literal not in text, f"{script.name} still contains {old_literal}"
