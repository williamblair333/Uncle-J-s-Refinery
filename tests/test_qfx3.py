"""qfx3 step 2 with REAL git and a real credential-store helper in a temp HOME (12-19)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_x3"))
import cred_step as cs  # noqa: E402
import qfx3  # noqa: E402

FAKE = "fake-token-0123456789abcdef"


class _Tty:
    def write(self, text):
        return len(text)

    def flush(self):
        pass

    def readline(self):
        return ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_step_3_cut_off_mid_run_is_journaled_and_undone(tmp_path, monkeypatch, capsys):
    """Review 12-19: a helper killed after the first install left sudoers changed with no journal entry, so undo
    could not find the backups. The run dir is journaled before the first install; undo uses it."""
    monkeypatch.setattr(qfx3.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(qfx3, "preflight", lambda home: None)
    monkeypatch.setattr(qfx3, "login", lambda q, tty: (None, [], None))
    monkeypatch.setattr(qfx3, "end_session", lambda q, session: None)
    q = type("Q", (), {"report": staticmethod(print), "stamp": staticmethod(lambda: "20261219"),
                       "_secrets": set(), "ApplyError": RuntimeError})
    undone = []

    class Se:
        class Refused(Exception):
            pass

        @staticmethod
        def run(user, backups, report, on_start):
            on_start("/var/backups/qfx3/20261219T1", ["/etc/sudoers.d/90-bill"])
            raise RuntimeError("root helper exited")   # SIGKILL of the helper after the install began

        @staticmethod
        def undo(run_dir):
            undone.append(run_dir)
            return True

    journal = qfx3.Journal(qfx3.state_dir() / "journal.json")
    journal.data.update(hosts=["gitea.home.arpa"], steps={"collaborator": {"added": [], "raised": {}},
                                                          "credential": {"removed": [], "backup": None}})
    journal.save()
    with pytest.raises(RuntimeError):
        qfx3.mode_apply(q, cs, Se, journal, tmp_path, ROOT, lambda: _Tty(), watch=lambda root: True)
    saved = qfx3.Journal(qfx3.state_dir() / "journal.json").data
    assert saved["sudoers_started"] == {"run_dir": "/var/backups/qfx3/20261219T1", "changed": ["/etc/sudoers.d/90-bill"]}
    assert "sudoers MAY be modified" in capsys.readouterr().out
    assert qfx3.mode_undo(q, cs, Se, qfx3.Journal(qfx3.state_dir() / "journal.json"), lambda: _Tty()) == 0
    assert undone == ["/var/backups/qfx3/20261219T1"]


@pytest.fixture
def home(tmp_path):
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "config", "--global", "credential.helper", "store"], env=env, check=True)
    for host, user in (("gitea.home.arpa", "bill"), ("192.0.2.10:3000", "bill"), ("github.com", "someone")):
        subprocess.run(["git", "credential", "approve"], env=env, check=True, text=True,
                       input=f"protocol=https\nhost={host}\nusername={user}\npassword={FAKE}-{host}\n\n")
    return env, tmp_path


def test_removes_only_the_named_hosts_and_backs_them_up(home):
    env, tmp = home
    out = []
    j = cs.remove(["gitea.home.arpa", "192.0.2.10:3000", "absent.example:3000"], tmp / "state/cred.json",
                  report=out.append, env=env)
    assert j["removed"] == ["gitea.home.arpa", "192.0.2.10:3000"]
    assert not cs.lookup("gitea.home.arpa", env) and not cs.lookup("192.0.2.10:3000", env)
    assert cs.lookup("github.com", env)["password"] == f"{FAKE}-github.com", "other hosts untouched"
    assert oct(os.stat(tmp / "state/cred.json").st_mode & 0o777) == "0o600"
    assert not any(FAKE in line for line in out) and "user bi***" in "\n".join(out)
    assert "absent.example:3000 none" in "\n".join(out)


def test_undo_puts_them_back(home):
    env, tmp = home
    backup = tmp / "state/cred.json"
    cs.remove(["gitea.home.arpa", "192.0.2.10:3000"], backup, report=lambda *_: None, env=env)
    assert cs.undo(backup, env) == ["gitea.home.arpa", "192.0.2.10:3000"]
    assert cs.lookup("gitea.home.arpa", env)["password"] == f"{FAKE}-gitea.home.arpa"


def test_nothing_stored_changes_nothing(home):
    env, tmp = home
    j = cs.remove(["nothing.example"], tmp / "state/cred.json", report=lambda *_: None, env=env)
    assert j == {"step": "credential", "removed": [], "backup": None}
    assert not (tmp / "state/cred.json").exists()


def test_lookup_never_prompts(home):
    env, _ = home
    proc = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import cred_step as c; "
                           "print(c.lookup('nothing.example'))", str(ROOT / "scripts/qf_x3")],
                          env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    assert proc.stdout.strip() == "{}"
