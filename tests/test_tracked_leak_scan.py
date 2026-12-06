"""scripts/tracked_leak_scan.py: whole-tree credential scan that prints where, never what."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/tracked_leak_scan.py"
FAKE_AWS = "AKIA" + "ABCDEFGHIJKLMNOP"  # built at runtime: 20 chars, the gate's AWS access key ID shape


def run(root):
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)], capture_output=True, text=True)


def repo(tmp_path, files, allow=""):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if allow:
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config/leak-scan-allow.txt").write_text(allow)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


def test_a_tracked_credential_is_reported_by_place_not_value(tmp_path):
    r = run(repo(tmp_path, {"a.txt": "ok\n", "conf/x.ini": f"key = {FAKE_AWS}\n"}))
    assert r.returncode == 1
    assert "conf/x.ini:1 AWS access key ID" in r.stdout
    assert FAKE_AWS not in r.stdout + r.stderr


def test_an_allowed_fixture_is_skipped_by_exact_path(tmp_path):
    root = repo(tmp_path, {"tests/fx.py": f"K = '{FAKE_AWS}'\n", "tests/other.py": f"K = '{FAKE_AWS}'\n"},
                allow="tests/fx.py  # fixture\n")
    r = run(root)
    assert r.returncode == 1
    assert "tests/fx.py" not in r.stdout
    assert "tests/other.py:1" in r.stdout


def test_untracked_and_binary_files_are_not_scanned(tmp_path):
    root = repo(tmp_path, {"clean.md": "nothing here\n"})
    (root / "untracked.txt").write_text(FAKE_AWS)
    (root / "bin.dat").write_bytes(b"\0" + FAKE_AWS.encode())
    subprocess.run(["git", "-C", str(root), "add", "bin.dat"], check=True)
    r = run(root)
    assert r.returncode == 0, r.stdout
    assert "1 skipped" in r.stdout


def test_the_real_tree_is_clean():
    r = run(ROOT)
    assert r.returncode == 0, r.stdout
