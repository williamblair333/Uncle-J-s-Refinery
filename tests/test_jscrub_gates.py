"""jscrub automation: the pre-commit staged-file scan and the audit's live canary.

precommit-scan.sh must block a commit whose staged text carries invisible Unicode,
judge the staged blob rather than the working tree, and never rewrite anything.
audit-repo.sh must fail loudly when the detector stops detecting.
"""

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCAN = REPO_ROOT / "scripts" / "jscrub" / "precommit-scan.sh"
AUDIT = REPO_ROOT / "scripts" / "jscrub" / "audit-repo.sh"
ZWSP = "\u200b"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    return repo


def scan(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCAN)], cwd=repo, capture_output=True, text=True,
                          env={**os.environ, "TMPDIR": str(repo.parent)})


def test_nothing_staged_passes(tmp_path):
    assert scan(make_repo(tmp_path)).returncode == 0


def test_clean_staged_file_passes(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "a.md").write_text("plain text\n")
    git(repo, "add", "a.md")
    assert scan(repo).returncode == 0


def test_invisible_unicode_blocks_and_file_is_untouched(tmp_path):
    repo = make_repo(tmp_path)
    f = repo / "docs" / "a.md"
    f.parent.mkdir()
    data = f"hid{ZWSP}den\n".encode()
    f.write_bytes(data)
    git(repo, "add", "docs/a.md")
    r = scan(repo)
    assert r.returncode == 1
    assert "commit blocked" in r.stderr
    assert f.read_bytes() == data  # report-only: never rewritten
    assert not list(f.parent.glob("*.bak*"))


def test_staged_blob_is_judged_not_working_tree(tmp_path):
    repo = make_repo(tmp_path)
    f = repo / "a.py"
    f.write_text(f"x = 1  # {ZWSP}\n")
    git(repo, "add", "a.py")
    f.write_text("x = 1\n")  # cleaned on disk but not re-staged
    assert scan(repo).returncode == 1


def test_untracked_extension_is_not_scanned(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "blob.bin").write_bytes(f"a{ZWSP}b".encode())
    git(repo, "add", "blob.bin")
    assert scan(repo).returncode == 0


def test_fixture_excluded_by_pathspec(tmp_path):
    repo = make_repo(tmp_path)
    f = repo / "tests" / "test_tg_security.py"
    f.parent.mkdir()
    f.write_text(f"s = '{ZWSP}'\n")
    git(repo, "add", "tests/test_tg_security.py")
    assert scan(repo).returncode == 0


# ── Pluggable rules (--rules / --pathspec). Synthetic values only: this repo is public.
RULES = """\
# synthetic rules for the test
deny  fake-serial  \\bSN-[0-9A-F]{8}\\b
deny  lab-addr     \\b192\\.0\\.2\\.[0-9]{1,3}\\b
allow SN-00000000
require vault-unencrypted  *vault*.yml  \\$ANSIBLE_VAULT;
"""


def rules_repo(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path)
    (repo / "rules.txt").write_text(RULES)
    return repo


def scan_rules(repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCAN), "--rules", "rules.txt", *extra], cwd=repo,
                          capture_output=True, text=True,
                          env={**os.environ, "TMPDIR": str(repo.parent)})


def test_rules_deny_blocks_and_hides_the_value(tmp_path):
    repo = rules_repo(tmp_path)
    (repo / "a.md").write_text("ok line\ndrive SN-1A2B3C4D here\n")
    git(repo, "add", "a.md")
    r = scan_rules(repo)
    assert r.returncode == 1
    assert "a.md:2:7: fake-serial" in r.stdout
    assert "1A2B3C4D" not in r.stdout + r.stderr  # never echo the blocked value


def test_rules_allow_lets_a_fake_value_through(tmp_path):
    repo = rules_repo(tmp_path)
    (repo / "a.md").write_text("example serial SN-00000000\n")
    git(repo, "add", "a.md")
    assert scan_rules(repo).returncode == 0


def test_rules_require_blocks_unencrypted_vault(tmp_path):
    repo = rules_repo(tmp_path)
    (repo / "group_vault.yml").write_text("wifi_psk: hunter2\n")
    (repo / "host_vault.yml").write_text("$ANSIBLE_VAULT;1.1;AES256\n6162\n")
    git(repo, "add", "group_vault.yml", "host_vault.yml")
    r = scan_rules(repo)
    assert r.returncode == 1
    assert "group_vault.yml:1:1: vault-unencrypted" in r.stdout
    assert "host_vault.yml" not in r.stdout


def test_rules_judge_staged_blob(tmp_path):
    repo = rules_repo(tmp_path)
    f = repo / "a.md"
    f.write_text("at 192.0.2.7\n")
    git(repo, "add", "a.md")
    f.write_text("clean\n")  # fixed on disk, not re-staged
    assert scan_rules(repo).returncode == 1


def test_missing_rules_file_fails_closed(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "a.md").write_text("plain\n")
    git(repo, "add", "a.md")
    r = scan_rules(repo)
    assert r.returncode == 1
    assert "not found" in r.stderr


def test_empty_or_bad_rules_fail_closed(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "a.md").write_text("plain\n")
    git(repo, "add", "a.md")
    for body in ("# only comments\n", "deny broken [unclosed\n", "block x y\n"):
        (repo / "rules.txt").write_text(body)
        r = scan_rules(repo)
        assert r.returncode == 1, body
        assert "rules_scan:" in r.stderr, body


def test_custom_pathspec_replaces_default(tmp_path):
    repo = rules_repo(tmp_path)
    (repo / "ps.sh").write_text("JSCRUB_PATHSPEC=('*.conf')\n")
    (repo / "mkosi.conf").write_text("Serial=SN-DEADBEEF\n")
    (repo / "a.md").write_text("SN-DEADBEEF\n")  # .md not in the custom pathspec
    git(repo, "add", "mkosi.conf", "a.md")
    r = scan_rules(repo, "--pathspec", "ps.sh")
    assert r.returncode == 1
    assert "mkosi.conf:1:8: fake-serial" in r.stdout
    assert "a.md" not in r.stdout


def test_audit_canary_fails_when_detector_is_broken(tmp_path):
    broken = tmp_path / "jscrub"
    broken.write_text("#!/usr/bin/env bash\nexit 0\n")  # detects nothing, ever
    broken.chmod(0o755)
    r = subprocess.run(["bash", str(AUDIT)], capture_output=True, text=True,
                       env={**os.environ, "JSCRUB_BIN": str(broken), "TMPDIR": str(tmp_path)})
    assert r.returncode == 3
    assert "canary not detected" in r.stderr
