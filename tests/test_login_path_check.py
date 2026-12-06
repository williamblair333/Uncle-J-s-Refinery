"""healthcheck.sh check_login_path: a fresh login shell without ~/.local/bin on PATH is named (hand-back bug 6)."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def function_source():
    text = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    m = re.search(r"^check_login_path\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert m, "check_login_path moved; update this test"
    return m.group(0)


def run(home, platform="linux"):
    stubs = ('step() { :; }; ok() { echo "OK $*"; }; warn() { echo "WARN $*"; }; '
             'na() { echo "NA $*"; }; hint() { echo "HINT $*"; }')
    script = f"{stubs}\nPLATFORM={platform}\n{function_source()}\ncheck_login_path\n"
    return subprocess.run(["bash", "-c", script], env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, timeout=30).stdout


def test_a_profile_that_adds_local_bin_is_ok(tmp_path):
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".profile").write_text('PATH="$HOME/.local/bin:$PATH"\n')
    assert run(tmp_path).startswith("OK ")


def test_no_profile_is_named_with_the_fix(tmp_path):
    out = run(tmp_path)
    assert out.startswith("WARN ")
    assert "cp -n /etc/skel/.profile ~/.profile" in out


def test_a_hanging_profile_is_na_not_a_hang(tmp_path):
    (tmp_path / ".profile").write_text("sleep 30\n")
    out = run(tmp_path)
    assert out.startswith("NA ")


def test_windows_is_not_checked(tmp_path):
    assert run(tmp_path, platform="windows").startswith("NA ")
