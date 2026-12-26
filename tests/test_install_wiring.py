"""Check full-install wiring without executing the installer."""

import os
import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def installer():
    return Path(os.environ.get("INSTALL_SH_UNDER_TEST", ROOT / "install.sh")).read_text()


def test_jcodemunch_init_skips_client_registration(installer):
    assert re.search(r'^\s*"\$\{EXE\[jcodemunch\]\}" init [^\n|]*--client none\b', installer, re.M)


def test_post_merge_hook_enabled_for_non_interactive_install(installer):
    block = installer.split("# --- 6c. Wire git post-merge hook", 1)[1]
    block = block.split("# Pre-commit hook", 1)[0]
    assert re.search(
        r'if prompt_yes_no "[^"]+" "\$\{WIRE_POST_MERGE:-y\}"; then',
        block,
    ), "prompt_yes_no takes the configured default silently in non-interactive mode"
    assert '"$STACK_ROOT/scripts/post-merge-hook.sh"' in block
    assert '"$STACK_ROOT/.git/hooks/post-merge"' in block
    assert re.search(r'\bln -\w+ "\$_HOOK_SRC" "\$_HOOK_DEST"', block)


def test_canary_pinned_after_embedding_setup(installer):
    pin = re.search(
        r'^\s*if bash "\$STACK_ROOT/scripts/pin-canary\.sh"; then', installer, re.M
    )
    assert pin, "installer should run the canary pin script"
    download = installer.index('"${EXE[jcodemunch]}" download-model')
    configure = installer.index(
        'write_env_var "$STACK_ROOT/.env" "JCODEMUNCH_EMBED_MODEL"'
    )
    assert download < configure < pin.start()


@pytest.mark.parametrize("check", ["jcodemunch-sessionstart", "keybindings"])
def test_doctor_applies_migration(installer, check):
    doctor = (ROOT / "scripts/refinery-doctor.sh").read_text()
    assert re.search(rf"^run_check {check}$", doctor, re.M)

    migration_loop = re.search(
        r"for _doctor_check in ([^;]+); do\s+"
        r'_doctor_rc=0\s+bash "\$_DOCTOR" --fix --check "\$_doctor_check"'
        r" \|\| _doctor_rc=\$\?",
        installer,
    )
    assert migration_loop and check in migration_loop[1].split(), (
        f"installer should run refinery-doctor --fix --check {check} and capture its status"
    )


@pytest.mark.parametrize("name", ["install.sh", "install-langfuse.sh"])
def test_installers_do_not_need_the_USER_variable(name):
    """Cron and bare containers leave USER unset, and `set -u` then ends the install halfway (seen 2026-12-26)."""
    code = [line for line in (ROOT / name).read_text().splitlines() if not line.lstrip().startswith("#")]
    assert [line for line in code if re.search(r"(?<!\\)\$\{?USER\b(?!:-)", line)] == []
