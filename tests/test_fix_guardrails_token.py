"""fix-guardrails-token.sh: a pasted Gitea token is refused, a commit hash in ordinary text isn't.

Incident 2026-10-19: a live Gitea credential was pasted in chat. The tokens here are made at run time.
"""
import json
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "scripts" / "fix-guardrails-token.sh"
OLD = [{"n": "AWS access key ID", "r": "\\bAKIA[0-9A-Z]{16}\\b"}]
T = secrets.token_hex(20)

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="needs jq")


def _run(path, *args):
    return subprocess.run(["bash", str(FIX), *args, str(path)], capture_output=True, text=True)


@pytest.fixture
def patched(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps(OLD))
    assert _run(path, "--check").returncode == 1
    done = _run(path)
    assert done.returncode == 0, done.stderr
    return path


def _hits(path, prompt):
    """The names that match, by the same jq test scan-secrets.sh runs."""
    out = subprocess.run(
        ["jq", "-rn", "--arg", "p", prompt, "--slurpfile", "pats", str(path),
         "$pats[0] | map(select(.r as $r | $p | test($r))) | .[].n"], capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


@pytest.mark.parametrize("before,after", [
    ("here is the gitea token: ", ""), ("", ""), ("\n", "\n"), ("GITEA_TOKEN=", ""), ('export TOKEN="', '"'),
    ("the token is ", ""), ("password ", " for bill"), ('{"token": "', '"}'), ("my secret: `", "` ok"),
    ("here is the gitea token\n", ""), ("password\r\n\n", "\n"),
])
def test_a_token_is_caught(patched, before, after):
    assert any("Gitea" in n for n in _hits(patched, before + T + after))


@pytest.mark.parametrize("before,after", [
    ("commit ", " is merged"), ("PR #1090, head ", ""), ("merge it\n", "\nthen pull"),
    ("bash ~/qfbg bill/x 3 --head ", ""), ("token script is at ", ""), ("token: ", "0123456789abcdef01234567"),
])
def test_a_hash_in_ordinary_text_passes(patched, before, after):
    assert _hits(patched, before + T + after) == []


def test_it_keeps_the_old_entries_and_runs_twice_without_a_change(patched):
    before = patched.read_bytes()
    assert json.loads(before)[:-1] == OLD and len(json.loads(before)) == 2
    assert _run(patched).returncode == 0 and _run(patched, "--check").returncode == 0
    assert patched.read_bytes() == before


@pytest.mark.parametrize("text", ["{", "{}", '[{"name": "x"}]'])
def test_an_unknown_list_is_left_as_it_is(tmp_path, text):
    path = tmp_path / "secrets.json"
    path.write_text(text)
    assert _run(path).returncode == 1
    assert path.read_text() == text and [p.name for p in tmp_path.iterdir()] == ["secrets.json"]


def test_no_list_is_no_error_and_the_installer_calls_it(tmp_path):
    assert _run(tmp_path / "none.json").returncode == 0
    assert "scripts/fix-guardrails-token.sh" in (REPO / "install-guardrails.sh").read_text()
