"""features/product-quality/retrofit.sh: whose repos count as William's (2026-12-03, quality
framework Stage 1 item 5).

Before: OWNER defaulted to `williamblair333` and was matched as a substring of the origin URL,
so every repo on William's Gitea (`http://10.0.0.100:3000/bill/...`) was skipped as a
"third-party clone", and a stranger's repo with that name anywhere in its URL was audited.
Each case is a throwaway repo whose origin is set by the test.
"""

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "features" / "product-quality" / "retrofit.sh"

OWN = {
    "gitea-http": "http://10.0.0.100:3000/bill/gitea-http.git",
    "gitea-nogit": "http://10.0.0.100:3000/bill/gitea-nogit",
    "gitea-user": "http://bill@10.0.0.100:3000/bill/gitea-user.git",
    "gitea-ssh": "ssh://git@10.0.0.100:2222/bill/gitea-ssh.git",
    "gitea-fqdn": "https://gitea.home.arpa/bill/gitea-fqdn.git",           # by name, 2026-12-18
    "gh-https": "https://github.com/williamblair333/gh-https.git",
    "gh-scp": "git@github.com:williamblair333/gh-scp.git",
    "gh-case": "https://GitHub.com/WilliamBlair333/gh-case",
}
THIRD_PARTY = {
    "yt-dlp": "https://github.com/yt-dlp/yt-dlp.git",
    "gh-bill": "https://github.com/bill/gh-bill.git",                   # a different bill
    "bot-fork": "http://10.0.0.100:3000/agent-bot/bot-fork.git",         # the agents' fork
    "lookalike": "https://github.com/someone/williamblair333-notes.git",  # name in the path
    "lookalike-host": "https://williamblair333.example.com/x/lookalike-host.git",
    "other-gitea": "http://10.0.0.99:3000/bill/other-gitea.git",
    "fqdn-bot": "https://gitea.home.arpa/agent-bot/fqdn-bot.git",          # agents' fork, by name
}


def _repo(root, name, origin):
    p = root / name
    p.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=p, check=True)
    subprocess.run(["git", "remote", "add", "origin", origin], cwd=p, check=True)
    (p / "README.md").write_text("# x\n")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    for name, origin in {**OWN, **THIRD_PARTY}.items():
        _repo(r, name, origin)
    _repo(r, "no-origin", "x")
    subprocess.run(["git", "remote", "remove", "origin"], cwd=r / "no-origin", check=True)
    return r


def _run(root, *args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k != "PRODUCT_AUDIT_OWNER"}
    env.update(env_extra or {})
    r = subprocess.run(["bash", str(SCRIPT), "--root", str(root),
                        "--out", str(root.parent / "audit.md"), *args],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    skipped = {line.split()[1] for line in r.stdout.splitlines() if "(third-party clone" in line}
    audited = {line.split()[1] for line in r.stdout.splitlines() if line.lstrip().startswith("!!")}
    return skipped, audited


def test_williams_gitea_and_github_repos_are_his(root):
    skipped, audited = _run(root)
    assert set(OWN) <= audited, set(OWN) - audited
    assert not set(OWN) & skipped


def test_third_party_clones_are_still_skipped(root):
    skipped, audited = _run(root)
    assert set(THIRD_PARTY) <= skipped, set(THIRD_PARTY) - skipped
    assert not set(THIRD_PARTY) & audited


def test_repo_without_origin_is_audited(root):
    # unchanged: no origin means a local project, never a clone
    _, audited = _run(root)
    assert "no-origin" in audited


def test_empty_owner_audits_everything(root):
    skipped, audited = _run(root, "--owner", "")
    assert not skipped
    assert set(OWN) | set(THIRD_PARTY) <= audited


def test_owner_option_takes_host_qualified_entries(root):
    skipped, audited = _run(root, "--owner", "github.com/yt-dlp")
    assert audited >= {"yt-dlp", "no-origin"}
    assert "gitea-http" in skipped and "gh-https" in skipped


def test_bare_owner_entry_matches_any_host(root):
    skipped, audited = _run(root, env_extra={"PRODUCT_AUDIT_OWNER": "bill"})
    assert {"gitea-http", "gh-bill", "other-gitea"} <= audited
    assert "gh-https" in skipped


# ── an explicit owner keeps its documented meaning (PR #474 review) ─────────────────────
# The help says `--owner STR` audits repos "whose origin contains STR". The host/owner
# parsing is the default only; a given --owner or PRODUCT_AUDIT_OWNER is a plain substring.

def test_owner_option_is_a_substring_of_the_origin(root):
    skipped, audited = _run(root, "--owner", "williamblair333")
    assert {"gh-https", "gh-scp", "lookalike", "lookalike-host", "no-origin"} <= audited
    assert {"gitea-http", "yt-dlp", "gh-bill"} <= skipped


def test_owner_from_the_environment_is_a_substring_too(root):
    skipped, audited = _run(root, env_extra={"PRODUCT_AUDIT_OWNER": "10.0.0.100:3000/bill"})
    assert {"gitea-http", "gitea-nogit", "gitea-user"} <= audited
    assert {"gitea-ssh", "gh-https", "other-gitea", "bot-fork"} <= skipped


def test_help_states_both_meanings():
    r = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True)
    assert "whose origin contains STR" in r.stdout
