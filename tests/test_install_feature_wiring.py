"""install.sh wires the product-quality and prompt-triggers hooks (QF Stage 4), idempotently."""
import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
MARKERS = {
    "product-quality": ["product-quality:product-md-check", "product-quality:pr-gate-guard"],
    "prompt-triggers": [
        "prompt-triggers:skill-name-trigger",
        "prompt-triggers:meta-trigger",
        "prompt-triggers:skill-router",
        "prompt-triggers:skill-gate",
        "prompt-triggers:alternatives-gate",
    ],
}


def _commands(settings: Path) -> list[str]:
    data = json.loads(settings.read_text())
    return [h.get("command", "") for groups in data.get("hooks", {}).values() for g in groups for h in g.get("hooks", [])]


def _run(feature: str, home: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_HOME"}
    env["HOME"] = str(home)
    r = subprocess.run(["bash", str(REPO / "features" / feature / "install.sh")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("feature", sorted(MARKERS))
def test_feature_installer_is_idempotent(tmp_path, feature):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "keep-me"}]}]}}))
    _run(feature, home)
    _run(feature, home)
    cmds = _commands(settings)
    for marker in MARKERS[feature]:
        assert sum(marker in c for c in cmds) == 1, f"{marker} wired {sum(marker in c for c in cmds)} times"
    assert "keep-me" in cmds, "an unrelated existing hook was lost"


def test_install_sh_calls_both_feature_installers_with_skips():
    text = (REPO / "install.sh").read_text()
    assert "for _feat in product-quality prompt-triggers; do" in text
    assert 'bash "$STACK_ROOT/features/$_feat/install.sh"' in text
    assert "MINGW*|MSYS*|CYGWIN*) _feat_skip=" in text
    assert "CLAUDE_HOME differs" in text
    # the new block sits after tool recipes (6b3) and before the optional features (6c)
    assert text.index("6b3. tool recipes") < text.index("for _feat in product-quality") < text.index("6c. Wire git post-merge")
