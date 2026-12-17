"""UJ_SECRETS_FILE for scout (QF Stage 1 X2b): agent's runner reads the clone's env file."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from scout import judge, run  # noqa: E402

KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in KEYS + ("UJ_SECRETS_FILE",):
        monkeypatch.delenv(k, raising=False)


def _envfile(d: Path, token="tok-from-file", mode=0o600, dmode=0o700) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, dmode)
    p = d / "envfile"
    p.write_text(f"TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_CHAT_ID='42'\n")
    os.chmod(p, mode)
    return p


def test_unset_reads_root_dotenv(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=tok-from-root\n")
    assert run._secrets_file(root) == root / ".env"
    assert run._env_value(root, "TELEGRAM_BOT_TOKEN") == "tok-from-root"


def test_unset_matches_main_behaviour(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    assert run._env_value(root, "TELEGRAM_BOT_TOKEN") == ""          # missing file
    (root / ".env").write_text("TELEGRAM_CHAT_ID=\"77\"\nOTHER=x\n")
    assert run._env_value(root, "TELEGRAM_BOT_TOKEN") == ""          # missing key
    assert run._env_value(root, "TELEGRAM_CHAT_ID") == "77"          # quotes stripped
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99")
    assert run._env_value(root, "TELEGRAM_CHAT_ID") == "99"          # environment wins


def test_root_owned_file_in_root_owned_dir_is_accepted(tmp_path, monkeypatch):
    p = "/etc/hostname"   # root:root, not g/o-writable, in /etc (root, 0755); only validated, never read
    st, dst = os.lstat(p), os.lstat("/etc")
    if st.st_uid != 0 or dst.st_uid != 0 or (st.st_mode | dst.st_mode) & 0o022:
        pytest.skip("no root-owned, non-writable /etc/hostname here")
    monkeypatch.setenv("UJ_SECRETS_FILE", p)
    assert run._secrets_file(tmp_path) == Path(p)


def test_file_owned_by_another_uid_is_refused(tmp_path, monkeypatch):
    p = _envfile(tmp_path / "clone")
    monkeypatch.setenv("UJ_SECRETS_FILE", str(p))
    real = os.geteuid()
    if real == 0:
        pytest.skip("running as root")
    monkeypatch.setattr(run.os, "geteuid", lambda: real + 1)   # the file and dir now belong to "someone else"
    with pytest.raises(ValueError):
        run._secrets_file(tmp_path)


def test_set_reads_that_file_not_root(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=tok-from-root\n")
    p = _envfile(tmp_path / "clone")
    monkeypatch.setenv("UJ_SECRETS_FILE", str(p))
    assert run._secrets_file(root) == p
    assert run._env_value(root, "TELEGRAM_BOT_TOKEN") == "tok-from-file"
    assert run._env_value(root, "TELEGRAM_CHAT_ID") == "42"


def test_environment_still_wins(tmp_path, monkeypatch):
    p = _envfile(tmp_path / "clone")
    monkeypatch.setenv("UJ_SECRETS_FILE", str(p))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok-from-env")
    assert run._env_value(tmp_path, "TELEGRAM_BOT_TOKEN") == "tok-from-env"


@pytest.mark.parametrize("case", ["relative", "empty", "missing", "symlink", "dir", "group-writable",
                                  "dir-other-writable", "dir-symlink", "other-writable",
                                  "dir-group-writable"])
def test_untrusted_file_is_refused(tmp_path, monkeypatch, case):
    p = _envfile(tmp_path / "clone")
    val = str(p)
    if case == "relative":
        # an existing, otherwise trusted file: only the absolute-path rule refuses it
        monkeypatch.chdir(tmp_path)
        assert os.path.isfile("clone/envfile")
        val = "clone/envfile"
    elif case == "other-writable":
        os.chmod(p, 0o602)
    elif case == "dir-group-writable":
        os.chmod(tmp_path / "clone", 0o720)
    elif case == "empty":
        val = ""
    elif case == "missing":
        val = str(tmp_path / "clone" / "nope")
    elif case == "symlink":
        (tmp_path / "clone" / "link").symlink_to(p)
        val = str(tmp_path / "clone" / "link")
    elif case == "dir":
        val = str(tmp_path / "clone")
    elif case == "group-writable":
        os.chmod(p, 0o620)
    elif case == "dir-other-writable":
        os.chmod(tmp_path / "clone", 0o702)
    elif case == "dir-symlink":
        (tmp_path / "clonelink").symlink_to(tmp_path / "clone")
        val = str(tmp_path / "clonelink" / "envfile")
    monkeypatch.setenv("UJ_SECRETS_FILE", val)
    with pytest.raises(ValueError):
        run._secrets_file(tmp_path)
    # a send-time read never falls back to the repo's own file
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=tok-from-root\n")
    assert run._env_value(tmp_path, "TELEGRAM_BOT_TOKEN") == ""


def test_main_refuses_before_running(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("UJ_SECRETS_FILE", "relative/envfile")
    monkeypatch.setenv("UJ_STATE_DIR", str(tmp_path / "st"))
    (tmp_path / "st").mkdir()
    called = []
    monkeypatch.setattr(run, "real_deps", lambda r: called.append(r))
    monkeypatch.setattr(judge, "inventory", lambda r: "INV")
    monkeypatch.setattr(run, "_lock_handle", None)
    rc = run.main(["run", "--root", str(tmp_path)])
    assert rc == 1
    assert not called
    assert "UJ_SECRETS_FILE" in capsys.readouterr().err
