"""q121: the push-runs-tests gate's match sees every way git is told to push (the real .claude/preflight.toml)."""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import preflight_gate as pg  # noqa: E402

GATE = next(g for g in pg.load_gates(REPO / ".claude/preflight.toml") if g["id"] == "push-runs-tests")


def matches(command: str) -> bool:
    return GATE["_re"].search(command) is not None


@pytest.mark.parametrize("command", [
    # shapes the gate already saw (must keep matching)
    "git push", "git push origin main", "cd /x && git push", "git -C /x push", 'git -C "/a b" push',
    "FOO=1 git push", "env git push", "command git push", "a; git push", "(git push)", "x && git push -f",
    # q121: shapes it missed
    "git -c color.ui=false push",
    "git --no-pager push",
    "git -C /g -c color.ui=false push",
    "git -c a.b=c -C /g push",
    "git --git-dir=/g/.git push", "git --git-dir /g/.git push", "git --work-tree /g push",
    "git --namespace x push", "git -p push", "git --config-env a.b=HOME push",
    'git "push"', "git 'push'", r"git \push",
    "git push origin HEAD # --help",
    "git push origin HEAD #--help",
    "exec git push", "nohup git push", "time git push", "timeout 30 git push",
    "git -c x=y push && git push",
])
def test_push_is_matched(command):
    assert matches(command), command


@pytest.mark.parametrize("command", [
    "git push --help", "git push origin --help", "git status", "git commit -m 'push it'",
    'git commit -m "then push"', "git log --grep push", "echo git push", "git pushx", "git fetch && echo push",
    "grep 'git push' README.md", "git help push",
])
def test_non_push_is_not_matched(command):
    assert not matches(command), command


def test_chained_dash_c_resolves_in_order(tmp_path):
    # git applies -C options in sequence: -C /base/a -C ../g lands in /base/g, not cwd/../g
    dirs = pg.command_dirs("git -C /base/a -C ../g push", str(tmp_path / "session"))
    assert any(Path(d) == Path("/base/a/../g") for d in dirs)
    assert str(tmp_path / "session") in dirs   # the old entries stay: only more places are checked


def test_chained_dash_c_with_other_options_between(tmp_path):
    dirs = pg.command_dirs("git -C /base/a -c k=v -C ../g push", str(tmp_path))
    assert any(Path(d) == Path("/base/a/../g") for d in dirs)
