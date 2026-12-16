"""Tests for UJ_STATE_DIR handling in scripts/scout/."""
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from scout import judge, run, store  # noqa: E402
from scout.gh import Facts  # noqa: E402

NOW = datetime.datetime(2026, 10, 17, 4, 15, tzinfo=datetime.timezone.utc)


def _setup_repo(root: Path, inbox=("o/r1",)):
    (root / "scout").mkdir(parents=True, exist_ok=True)
    (root / "scout" / "map.md").write_text("---\nreviewed: false\n---\n")
    (root / "scout" / "inbox.md").write_text("# Inbox\n" + "".join(f"- {x}\n" for x in inbox))
    store.save_answers(root / "scout" / "answers.json", {"finds": {}})


def _fake_deps():
    fact = Facts(1, "o/r1", "https://github.com/o/r1", "d", 10, "MIT",
                 "2026-10-01T00:00:00Z", False, False, [])
    return run.Deps(
        facts=lambda name: fact if name == "o/r1" else None,
        search=lambda q: [],
        readme=lambda name: "README",
        ask=lambda p, v: {"pick": "o/r1", "gap": "g", "take": "t", "risk": "r", "fit": True,
                          "scores": {"tokens": 3, "accuracy": 4, "creativity": 2, "offline": 5}},
        send=lambda text, kb: None,  # dry-safe: send fails -> keeps queued, no network
        now=NOW,
    )


def test_uj_state_dir_redirects_state_and_leaves_repo_state_empty(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    state_dir = tmp_path / "uj-state"
    state_dir.mkdir()
    _setup_repo(repo)
    monkeypatch.setenv("UJ_STATE_DIR", str(state_dir))
    monkeypatch.setattr(run, "real_deps", lambda r: _fake_deps())
    monkeypatch.setattr(judge, "inventory", lambda r: "INV")
    monkeypatch.setattr(run, "_lock_handle", None)

    rc = run.main(["run", "--root", str(repo)])
    assert rc == 0
    assert (state_dir / "scout.log").exists()
    assert (state_dir / "scout-queue.json").exists()
    assert (state_dir / "scout-run.lock").exists()
    assert not (repo / "state").exists()
    assert (repo / "scout" / "answers.json").exists()


def test_uj_state_dir_unset_uses_repo_state(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _setup_repo(repo)
    monkeypatch.delenv("UJ_STATE_DIR", raising=False)
    monkeypatch.setattr(run, "real_deps", lambda r: _fake_deps())
    monkeypatch.setattr(judge, "inventory", lambda r: "INV")
    monkeypatch.setattr(run, "_lock_handle", None)

    rc = run.main(["run", "--root", str(repo)])
    assert rc == 0
    assert (repo / "state" / "scout.log").exists()
    assert (repo / "state" / "scout-queue.json").exists()


def test_uj_state_dir_refuses_relative_path(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    _setup_repo(repo)
    monkeypatch.setenv("UJ_STATE_DIR", "relative/state")

    rc = run.main(["run", "--root", str(repo)])
    assert rc != 0
    err = capsys.readouterr().err
    assert "UJ_STATE_DIR" in err


def test_uj_state_dir_refuses_nonexistent_path(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    _setup_repo(repo)
    missing = tmp_path / "does-not-exist"
    monkeypatch.setenv("UJ_STATE_DIR", str(missing))

    rc = run.main(["run", "--root", str(repo)])
    assert rc != 0
    err = capsys.readouterr().err
    assert "UJ_STATE_DIR" in err


def test_uj_state_dir_honours_disabled_features(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    state_dir = tmp_path / "uj-state"
    state_dir.mkdir()
    _setup_repo(repo)
    (state_dir / "disabled-features").write_text("uncle-j-repo-scout\n")
    monkeypatch.setenv("UJ_STATE_DIR", str(state_dir))

    rc = run.main(["run", "--root", str(repo)])
    assert rc == 0
    assert "switched off" in capsys.readouterr().out
    assert not (state_dir / "scout.log").exists()
