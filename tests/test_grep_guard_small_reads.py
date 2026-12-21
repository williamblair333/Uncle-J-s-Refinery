"""grep-guard lets a command read a little named source, and still blocks tree searches and
big dumps (2026-12-21: 275 blocks in 15 days, most of them one-file greps and short ranges)."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "discipline" / "grep-guard.sh"
SINK = tempfile.mkdtemp(prefix="grep-guard-small-test-")   # denials never reach the live log


@pytest.fixture(scope="module")
def repo():
    """A git repo outside /tmp's allowed-location rule: paths are given relative to it."""
    base = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix=".small-read-", dir=base) as d:
        root = Path(d)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "src").mkdir()
        (root / "small.py").write_text("x = 1\n" * 100)              # 600 bytes
        (root / "mid.py").write_text("y = 22222\n" * 1000)           # 10 KB
        (root / "big.py").write_text("z = 333333333\n" * 20000)      # 280 KB
        for i in range(30):
            (root / "src" / f"m{i}.py").write_text("w = 4444\n" * 1000)
        yield root


def denied(cmd, cwd, **env):
    r = subprocess.run(["bash", str(HOOK)], capture_output=True, text=True, timeout=30,
                       input=json.dumps({"tool_input": {"command": cmd}, "session_id": "t", "cwd": str(cwd)}),
                       env={**{k: v for k, v in os.environ.items() if k != "GREP_GUARD_SMALL_READ"},
                            "UNCLE_J_PROJ_ROOT": SINK, **env})
    assert r.returncode == 0, r.stderr
    return '"deny"' in r.stdout.replace(" ", "")


SMALL = [
    "cat small.py",
    "cat mid.py",
    'grep -n "def test" big.py',
    'grep -n "def test" big.py | head -20',
    "grep -c z big.py",
    "sed -n 60,80p big.py",
    "sed -n '10,60p;100,140p' big.py",
    "sed -n '/^def x/,/^def y/p' big.py",
    "head -30 big.py",
    "head big.py",
    "head -c 512 big.py",
    "head --lines=30 big.py",
    "tail -n -10 big.py",
    "sed -n '$p' big.py",
    "sed -n -e 1,20p -e 40,60p big.py",
    "grep -e -m \u00b2 big.py",
    "grep -c TODO src/*.py",
    "grep -n -A3 foo big.py",
    "tail -n 20 big.py",
    "head -n 20 src/m1.py src/m2.py",
    "rg foo big.py",
    "for f in small.py mid.py; do cat $f; done",
    "grep -n foo big.py; sed -n 1,40p src/m1.py; cat small.py",
]
LARGE = [
    "cat big.py",
    "cat big.py | head -20",
    "cat mid.py src/m1.py",                    # each fits, together they don't
    "cat mid.py; cat src/m1.py",
    "sed -n 1,2000p big.py",
    "sed -n '50,$p' big.py",
    "sed s/a/b/ big.py",
    "tail -n +5 big.py",
    "head -n -5 big.py",
    "head -c 200000 big.py",
    "head -c 64K big.py",
    "head --bytes=1M big.py",
    "sed -n '1,+5000p' big.py",
    "sed -n -e 1,20p -e '30,$p' big.py",
    "grep -m 2000 z big.py",
    "grep -100 z big.py",
    "cat mid.py; cat mid.py",
    "grep -n -C 30 foo big.py",
    "grep -n -A 200 foo big.py",
    "cat src/*.py",
    "grep -n foo src/*.py",
    "grep -rn foo .",
    "grep -rn foo src",
    "rg foo",
    "rg foo src",
    "ls src/*.py | xargs cat",
    "find . -name '*.py' -exec cat {} +",
    "cat missing.py",                          # can't be sized
]


@pytest.mark.parametrize("cmd", SMALL)
def test_small_reads_allowed(cmd, repo):
    assert not denied(cmd, repo)
    assert denied(cmd, repo, GREP_GUARD_SMALL_READ="0"), "not a source read, so this case tests nothing"


@pytest.mark.parametrize("cmd", LARGE)
def test_large_reads_and_tree_searches_blocked(cmd, repo):
    assert denied(cmd, repo)


def test_python_module_run_through_a_variable_is_not_a_read(repo):
    assert not denied('PY=$(command -v python3); $PY -m pytest -q big.py', repo)
    assert denied('G=$(command -v cat); $G big.py', repo)
    assert denied('G=$(command -v grep); $G -m 5 foo big.py', repo)


def test_limit_is_configurable_and_a_bad_value_means_off(repo):
    assert denied("cat small.py", repo, GREP_GUARD_SMALL_READ="500")
    assert not denied("cat src/m1.py mid.py", repo, GREP_GUARD_SMALL_READ="30000")
    assert denied("cat small.py", repo, GREP_GUARD_SMALL_READ="lots")
