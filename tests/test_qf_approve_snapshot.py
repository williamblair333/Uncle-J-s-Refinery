"""Exercise snapshot approval against a local Git remote and fake Gitea."""

import json
import stat
import subprocess
import tempfile
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

from scripts.qf_approver import approve, snapshot


FIGURE = "QF figure / figure (pull_request)"
RECHECK = "QF recheck / recheck (pull_request)"
TOKEN = "test-only-gitea-token"


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def push(clone):
    git(clone, "add", "figures/demo")
    git(clone, "commit", "-m", "Update demo")
    git(clone, "push", "origin", "main")
    return git(clone, "rev-parse", "HEAD")


def manifest(root):
    lines = []
    for path in root.rglob("*"):
        if path.is_file():
            lines.append(f"{path.relative_to(root)}\0{sha256(path.read_bytes()).hexdigest()}\n")
    item = sha256("".join(sorted(lines)).encode()).hexdigest()[:12]
    return item


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / ".gitconfig"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    remote = tmp_path / "remote.git"
    clone = tmp_path / "clone"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    git(tmp_path, "clone", str(remote), str(clone))
    git(clone, "config", "user.name", "Snapshot Test")
    git(clone, "config", "user.email", "snapshot@example.invalid")
    root = clone / "figures/demo"
    (root / "sub").mkdir(parents=True)
    (root / "sheet.html").write_bytes(b"<p>Demo</p>\n")
    (root / "SOURCE.md").write_bytes(b"# Source\n")
    (root / "sub/x.txt").write_bytes(b"nested\n")
    main = push(clone)
    state = SimpleNamespace(
        clone=clone, root=root, parent=clone / "approved/demo", main=main,
        pr={"number": 5, "merged": True, "head": {"sha": main}},
        error=False,
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            prefix = "/api/v1/repos/o/r/commits/"
            head = state.pr["head"]["sha"]
            pages = f"{prefix}{head}/statuses?limit=50&page="
            if state.error:
                self.send_error(500, TOKEN)
                return
            if self.path == f"{prefix}{state.main}/pull":
                data = state.pr
            elif self.path.startswith(pages) and self.path[len(pages):].isdigit():
                start = (int(self.path[len(pages):]) - 1) * 50
                data = state.statuses[start:start + 50]
            else:
                self.send_error(404)
                return
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.gitea = f"http://127.0.0.1:{server.server_port}"
        state.statuses = [
            dict(id=i, context=context, status="success", creator=None,
                 target_url=f"{state.gitea}/o/r/actions/runs/7")
            for i, context in enumerate((FIGURE, RECHECK), 1)
        ]
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()

        def stop():
            server.shutdown()
            thread.join()
            server.server_close()

        state.stop = stop
        try:
            yield state
        finally:
            if thread.is_alive():
                stop()


def take(demo):
    return snapshot.snapshot("demo", demo.clone, "origin", demo.gitea, "o/r")


def assert_empty(demo):
    assert not demo.parent.exists() or not list(demo.parent.iterdir())
    assert not list(demo.clone.rglob(".stage-*"))


def refused(demo):
    with pytest.raises(snapshot.Refused) as exc:
        take(demo)
    assert_empty(demo)
    return str(exc.value)


def tree(root):
    return {
        str(path.relative_to(root)): (
            stat.S_IMODE(path.lstat().st_mode),
            path.read_bytes() if path.is_file() else None,
        )
        for path in [root, *root.rglob("*")]
    }


def test_sealed_snapshot(demo):
    item = manifest(demo.root)
    assert take(demo) == item
    target = demo.parent / item
    assert list(demo.parent.iterdir()) == [target]
    assert tree(target) == {
        ".": (0o555, None),
        "sheet.html": (0o444, b"<p>Demo</p>\n"),
        "SOURCE.md": (0o444, b"# Source\n"),
        "sub": (0o555, None),
        "sub/x.txt": (0o444, b"nested\n"),
    }


def test_duplicate_preserves_snapshot(demo):
    item = take(demo)
    before = tree(demo.parent)
    with pytest.raises(snapshot.Refused) as exc:
        take(demo)
    assert str(exc.value) == f"already approved: {item}"
    assert tree(demo.parent) == before
    assert not list(demo.clone.rglob(".stage-*"))


def test_unmerged(demo):
    demo.pr["merged"] = False
    assert "isn't merged" in refused(demo)


@pytest.mark.parametrize("context", [FIGURE, RECHECK])
@pytest.mark.parametrize("problem", ["missing", "pending", "failure", "creator", "other_repo"])
def test_requires_success_from_actions(demo, context, problem):
    entry = next(s for s in demo.statuses if s["context"] == context)
    if problem == "missing":
        demo.statuses.remove(entry)
    elif problem == "creator":
        entry["creator"] = {"login": "bill"}
    elif problem == "other_repo":
        entry["target_url"] = f"{demo.gitea}/o/other/actions/runs/7"
    else:
        entry["status"] = problem
    assert context in refused(demo)


def test_relative_actions_target_url_is_ci(demo):
    """Gitea Actions writes target_url relative ("/o/r/actions/runs/7/jobs/8"), as on anatomy-lab PR #26."""
    for s in demo.statuses:
        s["target_url"] = "/o/r/actions/runs/7/jobs/8"
    assert take(demo)


@pytest.mark.parametrize("url", [
    "/o/other/actions/runs/7", "/x/r/actions/runs/7", "o/r/actions/runs/7", "//evil/o/r/actions/runs/7",
    "/o/r/actions/runs/../../x", "/o/r/actions/runs/%2e%2e/%2e%2e/x", "/o/other/x?/o/r/actions/runs/7",
    "/o/other/x#/o/r/actions/runs/7", "http://evil.example/o/r/actions/runs/7", "{gitea}.evil/o/r/actions/runs/7",
    "{gitea}/o/other/actions/runs/7", "{gitea}//o/r/actions/runs/7",
])
def test_target_url_not_this_repos_runs_refused(demo, url):
    for s in demo.statuses:
        s["target_url"] = url.replace("{gitea}", demo.gitea)
    assert "not from CI" in refused(demo)


@pytest.mark.parametrize("newest_first", [True, False])
@pytest.mark.parametrize("newest", ["failure", "success"])
def test_highest_id_wins(demo, newest, newest_first):
    old = demo.statuses[0]
    old["status"] = "failure" if newest == "success" else "success"
    demo.statuses.insert(0 if newest_first else 2, dict(old, id=10, status=newest))
    if newest == "failure":
        assert FIGURE in refused(demo)
    else:
        assert take(demo) == manifest(demo.root)


def test_second_page(demo):
    demo.statuses[:0] = [
        dict(demo.statuses[0], id=i, context=f"unrelated-{i}") for i in range(3, 53)
    ]
    assert take(demo) == manifest(demo.root)


def test_changed_since_checked_head(demo):
    (demo.root / "sub/x.txt").write_bytes(b"changed")
    demo.main = push(demo.clone)
    assert refused(demo) == "figure changed since its checked PR"


@pytest.mark.parametrize("failure", ["500", "stopped"])
def test_api_error_hides_token(demo, failure):
    if failure == "stopped":
        demo.stop()
    else:
        demo.error = True
    message = refused(demo)
    assert TOKEN not in message
    assert "Gitea API request failed" in message


def test_symlink(demo):
    (demo.root / "link").symlink_to("sheet.html")
    demo.main = push(demo.clone)
    demo.pr["head"]["sha"] = demo.main
    assert "symlink" in refused(demo)


def test_cli(demo, capsys):
    args = [
        "snapshot", "demo", "--repo", str(demo.clone), "--remote", "origin",
        "--gitea", demo.gitea, "--slug", "o/r",
    ]
    demo.pr["merged"] = False
    assert approve.main(args) == 1
    assert capsys.readouterr().err.startswith("refused: the PR")
    assert_empty(demo)
    demo.pr["merged"] = True
    assert approve.main(args) == 0
    assert capsys.readouterr().out == f"{manifest(demo.root)}\n"


def test_partial_fill_removed_before_retry(demo, monkeypatch):
    item = manifest(demo.root)

    def fail(stage, target):
        assert target == demo.parent / item
        (target / "sheet.html").write_bytes((stage / "sheet.html").read_bytes())
        raise OSError("interrupted fill")

    with monkeypatch.context() as patch:
        patch.setattr(snapshot, "_fill", fail)
        with pytest.raises(OSError, match="interrupted fill"):
            take(demo)
    assert_empty(demo)
    assert take(demo) == item
    assert (demo.parent / item / "sheet.html").read_bytes() == b"<p>Demo</p>\n"
