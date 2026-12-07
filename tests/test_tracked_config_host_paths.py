"""Keep tracked hook commands portable across checkouts."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SETTINGS = Path(".claude/settings.json")
OLD_ROOT = "/opt/proj/Uncle-J-s-Refinery"


def hook_commands(settings):
    for groups in settings["hooks"].values():
        for group in groups:
            for hook in group["hooks"]:
                if "command" in hook:
                    yield hook["command"]


def test_tracked_config_has_no_host_paths():
    settings = json.loads((ROOT / SETTINGS).read_text())
    assert "/opt/proj/" not in (ROOT / "GEMINI.md").read_text()
    for command in hook_commands(settings):
        assert "/opt/proj/" not in command
        # Remove double-quoted project paths, then look for any remaining reference.
        unquoted = re.sub(r'"\$CLAUDE_PROJECT_DIR(?:/[^"]*)?"', "", command)
        assert "CLAUDE_PROJECT_DIR" not in unquoted, command


@pytest.mark.parametrize(
    "feature, hooks, dependencies",
    [
        ("auto-skill", {"uncle-j-auto-skill": "skill-suggest.sh"},
         ["scripts/skill-suggest.sh"]),
        ("skill-manager", {
            "uncle-j-skill-manager-session": "skill-link.sh link",
            "uncle-j-skill-manager-stop": "skill-link.sh unlink",
        }, ["lib/feature-helpers.sh", "scripts/skill-link.sh"]),
        ("telegram-notify", {"uncle-j-session-notify": "session-notify.sh"},
         ["scripts/session-notify.sh"]),
    ],
)
@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy"])
def test_installer_updates_hook_in_place(tmp_path, feature, hooks, dependencies, legacy):
    repo = tmp_path / "repo copy"
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    installer = f"features/{feature}/install.sh"
    for relative in [SETTINGS, installer, *dependencies, "lib/notify.sh", "lib/notify-telegram.sh"]:
        destination = repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)

    # Both notification installers can send a test message. Use a fake token and
    # intercept curl while allowing the installers and notification code to run.
    (repo / ".env").write_text(
        "TELEGRAM_BOT_TOKEN=fake-token\nTELEGRAM_CHAT_ID=123\nNOTIFY_CHANNEL=telegram\n"
    )
    for name, script in {
        "claude": "#!/bin/sh\nexit 0\n",
        "curl": "#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' '{\"ok\":true}'\n",
    }.items():
        shim = bin_dir / name
        shim.write_text(script)
        shim.chmod(0o755)

    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CLAUDE_PROJECT_DIR": str(repo),
    }
    settings_path = repo / SETTINGS
    expected = settings_path.read_bytes()
    if legacy:
        settings = json.loads(expected)
        for groups in settings["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    for marker, script in hooks.items():
                        if hook.get("command", "").endswith(f"# {marker}"):
                            hook["command"] = (
                                f"[ -d {OLD_ROOT} ] || exit 0; "
                                f"bash {OLD_ROOT}/scripts/{script}  # {marker}"
                            )
        settings_path.write_text(json.dumps(settings, indent=2) + "\n")

    def install(*args):
        subprocess.run(
            ["bash", installer, *args], cwd=repo, env=env, check=True, timeout=30,
        )

    install()
    commands = list(hook_commands(json.loads(settings_path.read_bytes())))
    for marker in hooks:
        matching = [command for command in commands if command.endswith(f"# {marker}")]
        assert len(matching) == 1
        assert '"$CLAUDE_PROJECT_DIR/scripts/' in matching[0]
    assert settings_path.read_bytes() == expected

    install()
    assert settings_path.read_bytes() == expected

    install("--uninstall")
    for command in hook_commands(json.loads(settings_path.read_bytes())):
        assert all(f"# {marker}" not in command for marker in hooks)


def test_checkpoint_guard_requires_main_checkout(tmp_path):
    settings = json.loads((ROOT / SETTINGS).read_text())
    command = next(
        hook["command"]
        for group in settings["hooks"]["PostToolUse"]
        if group["matcher"] == "Write|Edit"
        for hook in group["hooks"]
        if hook.get("statusMessage") == "Checkpointing..."
    )
    guard, remainder = command.split(" || exit 0;", 1)
    assert remainder.startswith(" git add -u ")

    main = tmp_path / "main checkout"
    main.mkdir()
    linked = tmp_path / "linked worktree"

    def git(*args, stdin=None):
        return subprocess.run(
            ["git", "-c", "user.name=Hook Test", "-c", "user.email=hook@example.test",
             *args],
            cwd=main, input=stdin, capture_output=True, text=True, check=True,
        ).stdout.strip()

    git("init")
    tree = git("mktree", stdin="")
    revision = git("commit-tree", tree, "-m", "Worktree fixture")
    git("worktree", "add", "--detach", str(linked), revision)

    for cwd, project_dir, expected in [
        (main, main, 0),
        (linked, linked, 1),
        (linked, main, 1),
        (main, None, 1),
    ]:
        env = os.environ.copy()
        env.pop("CLAUDE_PROJECT_DIR", None)
        if project_dir is not None:
            env["CLAUDE_PROJECT_DIR"] = str(project_dir)
        result = subprocess.run(["bash", "-c", guard], cwd=cwd, env=env, timeout=10)
        assert result.returncode == expected


def test_gemini_installer_reproduces_tracked_block_at_any_path(tmp_path):
    """The installer rewrites GEMINI.md's marked block; from a checkout at another path it
    must reproduce the tracked file byte for byte, twice (no host path in the block)."""
    repo = tmp_path / "some other path" / "refinery"
    feature = repo / "features" / "gemini-integration"
    feature.parent.mkdir(parents=True)
    shutil.copytree(ROOT / "features" / "gemini-integration", feature)
    tracked = (ROOT / "GEMINI.md").read_bytes()
    (repo / "GEMINI.md").write_bytes(tracked)
    env = {**os.environ, "HOME": str(tmp_path / "home")}
    for _ in range(2):
        subprocess.run(["bash", str(feature / "install.sh")], cwd=repo, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60)
        assert (repo / "GEMINI.md").read_bytes() == tracked
