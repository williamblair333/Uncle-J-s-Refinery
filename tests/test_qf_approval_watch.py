"""approval-watch: William's approval (review or auto-merge) on the pinned head, CI green, then break-glass.

The rules are unit-tested on Gitea-shaped data; the chain (real CLI -> real Gitea 28.4.0 -> real break_glass.py ->
merged PR, protection restored) runs on a throwaway container of the image the live server runs. Field shapes were
read off that image on 12-18: a push marks an approval stale, a later REQUEST_CHANGES dismisses it, and auto-merge
shows only as timeline entries (pull_scheduled_merge / pull_cancel_scheduled_merge) that a push does not cancel.
The container tests skip when docker or the image is missing (CI job containers have no docker): run them locally.
"""
import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import qf_approval_watch as aw  # noqa: E402

IMAGE = "docker.gitea.com/gitea:28.4.0"
HEAD = "a" * 40
OLD = "b" * 40


def rv(rid, state, login="bill", commit=HEAD, stale=False, dismissed=False):
    return {"id": rid, "state": state, "user": {"login": login}, "commit_id": commit, "stale": stale,
            "dismissed": dismissed, "submitted_at": "t"}


def tl(cid, kind, login="bill", pushed=(HEAD,)):
    body = json.dumps({"is_force_push": False, "commit_ids": list(pushed)}) if kind == "pull_push" else ""
    return {"id": cid, "type": kind, "user": {"login": login}, "created_at": "t", "body": body}


# ---- rules -------------------------------------------------------------------------------------------------------

def test_approval_on_the_current_head_counts():
    assert aw.review_approval([rv(1, "APPROVED")], "bill", HEAD)


def test_a_comment_after_the_approval_does_not_cancel_it():
    assert aw.review_approval([rv(1, "APPROVED"), rv(2, "COMMENT")], "bill", HEAD)


@pytest.mark.parametrize("reviews", [
    [],
    [rv(1, "APPROVED", commit=OLD)],
    [rv(1, "APPROVED", stale=True)],
    [rv(1, "APPROVED", dismissed=True)],
    [rv(1, "APPROVED"), rv(2, "REQUEST_CHANGES")],
    [rv(1, "APPROVED", login="qf-merger")],
    [rv(1, "COMMENT")],
], ids=["none", "old-head", "stale", "dismissed", "changes-requested-later", "someone-else", "comment-only"])
def test_these_are_not_approval(reviews):
    assert aw.review_approval(reviews, "bill", HEAD) is None


def test_schedule_after_the_last_push_counts():
    assert aw.scheduled_merge([tl(1, "pull_push"), tl(2, "pull_scheduled_merge")], "bill", HEAD)


def test_order_is_the_timeline_id_not_the_list_order():
    assert aw.scheduled_merge([tl(2, "pull_scheduled_merge"), tl(1, "pull_push")], "bill", HEAD)


@pytest.mark.parametrize("timeline", [
    [tl(1, "pull_push")],
    [tl(1, "pull_scheduled_merge"), tl(2, "pull_push")],
    [tl(1, "pull_push"), tl(2, "pull_scheduled_merge"), tl(3, "pull_cancel_scheduled_merge")],
    [tl(1, "pull_push"), tl(2, "pull_scheduled_merge", login="qf-merger")],
    [tl(1, "pull_push", pushed=(OLD,)), tl(2, "pull_scheduled_merge")],   # head moved, push entry not written yet
    [tl(2, "pull_scheduled_merge")],                                       # no push entry at all: fail closed
], ids=["never", "pushed-after", "cancelled", "someone-else", "push-entry-lags", "no-push-entry"])
def test_these_are_not_a_schedule(timeline):
    assert aw.scheduled_merge(timeline, "bill", HEAD) is None


@pytest.mark.parametrize("reviews, vetoed", [
    ([rv(1, "REQUEST_CHANGES")], True),
    ([rv(1, "APPROVED"), rv(2, "REQUEST_CHANGES")], True),
    ([rv(1, "REQUEST_CHANGES", dismissed=True)], False),
    ([rv(1, "REQUEST_CHANGES"), rv(2, "APPROVED")], False),
    ([rv(1, "REQUEST_CHANGES", login="qf-merger")], False),
], ids=["changes", "changes-after-approve", "dismissed", "approved-after", "someone-else"])
def test_requested_changes_veto_a_standing_schedule(reviews, vetoed):
    assert aw.changes_requested(reviews, "bill") is vetoed


class _Fake:
    def __init__(self, replies):
        self.replies = list(replies)

    def __call__(self, base, token, method, path, payload=None, allow_error_status=False):
        code, data = self.replies.pop(0)
        return code, data, ""


@pytest.mark.parametrize("code, error", [
    (502, aw.gitea_pr.GiteaTransientError),
    (503, aw.gitea_pr.GiteaTransientError),
    (429, aw.gitea_pr.GiteaTransientError),
    (401, aw.gitea_pr.GiteaAuthError),
    (404, aw.gitea_pr.GiteaAPIError),
])
def test_http_errors_are_sorted_retryable_or_fatal(monkeypatch, code, error):
    monkeypatch.setattr(aw.gitea_pr, "api_request", _Fake([(code, None)]))
    with pytest.raises(error) as caught:
        aw.Gitea("https://g", "o/r", "tok").get("/pulls/1")
    assert type(caught.value) is error


@pytest.mark.parametrize("path, data", [("/pulls/1", [1, 2]), ("/pulls/1/reviews", {"a": 1})])
def test_a_wrong_json_shape_stops_cleanly(monkeypatch, path, data):
    monkeypatch.setattr(aw.gitea_pr, "api_request", _Fake([(200, data)]))
    g = aw.Gitea("https://g", "o/r", "tok")
    with pytest.raises(aw.Stop):
        g.pages(path) if path.endswith("reviews") else g.get(path)


def test_a_transient_error_mid_watch_is_retried(monkeypatch):
    pr = {"state": "open", "merged": False, "head": {"sha": HEAD}}
    monkeypatch.setattr(aw.gitea_pr, "api_request", _Fake([(502, None)] + [(200, pr), (200, []), (200, [])] * 3))
    args = aw.parse(["o/r", "1", "--head", HEAD, "--deadline-min", "0"])
    ticks = iter(range(100))
    with pytest.raises(aw.Stop) as stop:
        aw.watch(args, aw.Gitea("https://g", "o/r", "tok"), sleep=lambda s: None, clock=lambda: next(ticks))
    assert stop.value.kind == "deadline"


# ---- retired at X3 (12-19): no stored credential, or not bill's -> refuse up front, point to ~/qfbg ----------------

def _no_watch(monkeypatch):
    called = []
    monkeypatch.setattr(aw, "watch", lambda args, g: called.append(g.token) or 0)
    return called


def test_no_credential_refuses_with_the_qfbg_step(monkeypatch, capsys):
    called = _no_watch(monkeypatch)

    def missing(base):
        raise aw.gitea_pr.GiteaAPIError("Gitea token not found in GITEA_TOKEN or git credential fill")

    monkeypatch.setattr(aw.gitea_pr, "resolve_token", missing)
    assert aw.main(["bill/r", "7"]) == aw.EXIT["retired"] == 10
    out = capsys.readouterr().out
    assert "retired at X3" in out and "bash ~/qfbg bill/r 7 --head" in out and not called


def test_an_agent_bot_credential_refuses_before_watching(monkeypatch, capsys):
    called = _no_watch(monkeypatch)
    monkeypatch.setattr(aw.gitea_pr, "resolve_token", lambda base: "agent-tok")
    monkeypatch.setattr(aw.gitea_pr, "api_request", _Fake([(200, {"login": "agent-bot"})]))
    assert aw.main(["bill/r", "7"]) == 10
    out = capsys.readouterr().out
    assert "credential is 'agent-bot'" in out and "agent-tok" not in out and not called


@pytest.mark.parametrize("code, body", [(200, {"login": "bill"}), (403, None)])
def test_bill_or_a_token_without_read_user_keeps_watching(monkeypatch, code, body):
    called = _no_watch(monkeypatch)
    monkeypatch.setattr(aw.gitea_pr, "resolve_token", lambda base: "bill-tok")
    monkeypatch.setattr(aw.gitea_pr, "api_request", _Fake([(code, body)]))
    assert aw.main(["bill/r", "7"]) == 0 and called == ["bill-tok"]


# ---- real chain ----------------------------------------------------------------------------------------------------

def _docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def _have_image():
    if not shutil.which("docker"):
        return False
    try:
        return _docker("image", "inspect", IMAGE, check=False).returncode == 0
    except OSError:
        return False


real = pytest.mark.skipif(not _have_image(), reason=f"needs docker and {IMAGE}")


def _call(url, auth, method, path, body=None):
    req = urllib.request.Request(url + "/api/v1" + path, method=method,
                                 headers={"Authorization": auth, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


@pytest.fixture(scope="module")
def gitea(tmp_path_factory):
    name = "qfaw-real-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::3000",
            "-e", "GITEA__security__INSTALL_LOCK=true", "-e", "GITEA__database__DB_TYPE=sqlite3",
            "-e", "GITEA__service__DISABLE_REGISTRATION=true", IMAGE)
    try:
        port = _docker("port", name, "3000/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                with urllib.request.urlopen(url + "/api/healthz", timeout=2):
                    break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.5)
        else:
            pytest.fail("throwaway gitea never became healthy")
        password = "Pw-" + secrets.token_hex(12)
        for user, admin in (("bill", True), ("wk", False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user,
                    "--password", password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
            _docker(*(args + (["--admin"] if admin else [])))
        bill = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        wk = "Basic " + base64.b64encode(f"wk:{password}".encode()).decode()
        _call(url, bill, "POST", "/user/repos", {"name": "r", "auto_init": True, "default_branch": "main"})
        _call(url, bill, "PUT", "/repos/bill/r/collaborators/wk", {"permission": "write"})
        _call(url, bill, "POST", "/repos/bill/r/branch_protections",
              {"rule_name": "main", "enable_status_check": True, "status_check_contexts": ["ci/x"],
               "protected_file_patterns": "protected/*", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill"]})
        token = _call(url, bill, "POST", "/users/bill/tokens",
                      {"name": "aw-" + secrets.token_hex(3), "scopes": ["write:repository", "read:issue", "read:user"]})["sha1"]
        # read:issue: the timeline (auto-merge entries) is an issue endpoint; without it Gitea answers 403.
        # William's own credential path: git credential fill from bill's store, in a home of its own.
        home = tmp_path_factory.mktemp("home")
        (home / "creds").write_text(f"http://bill:{token}@127.0.0.1:{port}\n")
        (home / ".gitconfig").write_text(f"[credential]\n\thelper = store --file={home / 'creds'}\n")
        yield {"url": url, "bill": bill, "wk": wk, "home": home}
    finally:
        _docker("rm", "-f", name, check=False)


def _pr(g, branch):
    """wk opens a PR that changes a protected file (what break-glass exists for)."""
    _call(g["url"], g["wk"], "POST", "/repos/bill/r/contents/protected/" + branch,
          {"content": base64.b64encode(branch.encode()).decode(), "new_branch": branch, "message": branch})
    pr = _call(g["url"], g["wk"], "POST", "/repos/bill/r/pulls", {"head": branch, "base": "main", "title": branch})
    return pr["number"], pr["head"]["sha"]


def _status(g, sha, state):
    _call(g["url"], g["bill"], "POST", f"/repos/bill/r/statuses/{sha}", {"state": state, "context": "ci/x"})


def _push(g, branch):
    _call(g["url"], g["wk"], "POST", "/repos/bill/r/contents/more-" + branch,
          {"content": base64.b64encode(b"more").decode(), "branch": branch, "message": "more"})


def _start(g, pr, *extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITEA_", "XDG_"))}
    env.update(HOME=str(g["home"]), GITEA_URL=g["url"], GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / "qf_approval_watch.py"), "bill/r", str(pr),
                             "--interval", "1", "--deadline-min", "1.5", *extra],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _wait_for(proc, words, timeout=60):
    seen = []
    end = time.time() + timeout
    while time.time() < end:
        line = proc.stdout.readline()
        if not line:
            break
        seen.append(line)
        if words in line:
            return seen
    pytest.fail(f"never saw {words!r}: {''.join(seen)}")


def _finish(proc, seen, timeout=120):
    out, _ = proc.communicate(timeout=timeout)
    return proc.returncode, "".join(seen) + out


def _rule(g):
    return _call(g["url"], g["bill"], "GET", "/repos/bill/r/branch_protections/main")


@real
def test_review_approval_then_green_ci_merges_by_break_glass(gitea):
    pr, head = _pr(gitea, "rev")
    proc = _start(gitea, pr)
    seen = _wait_for(proc, "not approved yet")
    _status(gitea, head, "success")
    time.sleep(2)
    assert proc.poll() is None, "merged before William approved"
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    rc, out = _finish(proc, seen)
    assert rc == 0, out
    assert "MERGED bill/r#" in out and "review" in out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is True
    rule = _rule(gitea)
    assert rule["protected_file_patterns"] == "protected/*" and rule["status_check_contexts"] == ["ci/x"]


@real
def test_auto_merge_scheduled_by_william_merges_by_break_glass(gitea):
    pr, head = _pr(gitea, "sched")
    proc = _start(gitea, pr)
    seen = _wait_for(proc, "not approved yet")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/merge",
          {"Do": "merge", "merge_when_checks_succeed": True})
    seen += _wait_for(proc, "auto-merge scheduled by bill")
    _status(gitea, head, "success")
    rc, out = _finish(proc, seen)
    assert rc == 0, out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is True
    assert _rule(gitea)["protected_file_patterns"] == "protected/*"


@real
def test_changes_requested_after_scheduling_vetoes_the_schedule(gitea):
    pr, head = _pr(gitea, "veto")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/merge",
          {"Do": "merge", "merge_when_checks_succeed": True})
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "REQUEST_CHANGES", "body": "no", "commit_id": head})
    _status(gitea, head, "success")
    proc = _start(gitea, pr, "--deadline-min", "0.1")
    rc, out = _finish(proc, [])
    assert rc == aw.EXIT["deadline"], out
    assert "auto-merge scheduled" not in out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False


@real
def test_a_push_after_approval_stops_the_watch_unmerged(gitea):
    pr, head = _pr(gitea, "moved")
    proc = _start(gitea, pr)
    seen = _wait_for(proc, "not approved yet")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    seen += _wait_for(proc, "APPROVED by bill")
    _push(gitea, "moved")
    rc, out = _finish(proc, seen)
    assert rc == aw.EXIT["head_moved"], out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False


@real
def test_failed_ci_stops_the_watch_unmerged(gitea):
    pr, head = _pr(gitea, "red")
    _status(gitea, head, "failure")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    proc = _start(gitea, pr)
    rc, out = _finish(proc, [])
    assert rc == aw.EXIT["ci_failed"], out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False


@real
def test_an_approval_of_an_older_head_is_not_approval(gitea):
    pr, head = _pr(gitea, "stale")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    _push(gitea, "stale")
    new = _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["head"]["sha"]
    _status(gitea, new, "success")
    proc = _start(gitea, pr, "--deadline-min", "0.1")
    rc, out = _finish(proc, [])
    assert rc == aw.EXIT["deadline"], out
    assert "not approved yet" in out
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False


@real
def test_a_bad_token_exits_8_without_printing_it(gitea):
    pr, _ = _pr(gitea, "auth")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITEA_"))}
    env.update(HOME=str(gitea["home"]), GITEA_URL=gitea["url"], GITEA_TOKEN="not-a-real-token-123")
    proc = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "qf_approval_watch.py"), "bill/r", str(pr)],
                          env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == aw.EXIT["api"]
    assert "not-a-real-token-123" not in proc.stdout + proc.stderr
