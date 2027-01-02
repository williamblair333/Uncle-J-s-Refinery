"""just approve from summary to posted approval: the real approve.py in a terminal, the real desk.py, a stand-in Gitea
and a stand-in key."""

import base64
import importlib.util
import json
import os
import pty
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.test_regent import regent
from tests.test_regent_sign import Desk as Keys

ROOT = Path(__file__).resolve().parents[1]
HEAD, NEWER = "a" * 40, "b" * 40
BLINK = "Touch the key to approve"
PR = "/api/v1/repos/bill/autark/pulls/42"


class Gitea(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.posted, self.tier, self.diff = [], "tier: critical\n", "diff --git a/x b/x\n+one new line\n"
        self.files = [{"filename": "docs/x.md", "status": "changed", "additions": 3, "deletions": 1}]
        self.checks = [{"context": "CI / tests", "status": "success", "id": 1, "created_at": "2026-12-30T10:00:00Z"}]
        self.while_read, self.reviews, self.more = None, [], []     # more: further open PRs, as full rows
        self.pr = {"number": 42, "title": "Better docs", "user": {"login": "visitor"}, "body": "Why: it was unclear.",
                   "html_url": self.url + "/bill/autark/pulls/42", "state": "open", "merged": False, "draft": False,
                   "labels": [], "mergeable": True, "base": {"ref": "main"},
                   "updated_at": "2026-12-30T10:00:00Z", "changed_files": 1,
                   "head": {"sha": HEAD, "repo": {"full_name": "bill/autark"}}}


class Handler(BaseHTTPRequestHandler):
    def reply(self, data, code=200, total=None):
        raw = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(code)
        if total is not None:
            self.send_header("X-Total-Count", str(total))
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):   # noqa: N802
        gitea, path = self.server, self.path.partition("?")[0]
        assert self.headers["Authorization"] == "token desk-secret"
        other = next((pr for pr in gitea.more if (path + "/").removesuffix(".diff/").startswith(
            f"/api/v1/repos/{pr['repo']}/pulls/{pr['number']}")
            and path.split("/pulls/")[1].split("/")[0].split(".")[0] == str(pr["number"])), None)
        if path in ("/api/v1/repos/bill/autark/pulls", "/api/v1/repos/bill/spore/pulls"):
            rows = [{"number": pr["number"]} for pr in [gitea.pr, *gitea.more]
                    if pr["state"] == "open" and path.startswith(f"/api/v1/repos/{pr.get('repo', 'bill/autark')}/")]
            self.reply(rows, total=len(rows))
        elif path in ("/api/v1/repos/bill/autark", "/api/v1/repos/bill/spore"):
            self.reply({"default_branch": "main"})
        elif path.endswith("/reviews"):
            rows = other["reviews"] if other else gitea.reviews
            self.reply(rows, total=len(rows))
        elif other and path.endswith(".diff"):
            self.reply(gitea.diff)
        elif other and path.endswith("/files"):
            self.reply(other["files"], total=len(other["files"]))
        elif other:
            self.reply(other)
        elif path == PR:
            self.reply(gitea.pr)
        elif path == PR + ".diff":
            if gitea.while_read:
                gitea.while_read()
            self.reply(gitea.diff)
        elif path == PR + "/files":
            self.reply(gitea.files, total=len(gitea.files))
        elif path.endswith("/status"):
            self.reply({"statuses": gitea.checks or None, "total_count": len(gitea.checks)})
        elif path.endswith("/contents/.quality/tier") and gitea.tier:
            self.reply({"content": base64.b64encode(gitea.tier.encode()).decode()})
        else:
            self.reply({"message": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posted.append((self.path, body))
        self.reply({"id": 1})

    def log_message(self, *args):
        pass


class House:
    """A stand-in Gitea, a key and the two folders, with the real desk running between them."""

    def __init__(self, tmp_path):
        self.keys, self.gitea = Keys(tmp_path), Gitea()
        threading.Thread(target=self.gitea.serve_forever, daemon=True).start()
        self.inbox, self.out = tmp_path / "in", tmp_path / "out"
        self.inbox.mkdir()
        self.env = {**os.environ, "REGENT_DESK_IN": str(self.inbox), "REGENT_DESK_OUT": str(self.out),
                    "GITEA_URL": self.gitea.url, "REGENT_KEYS": str(self.keys.keys), "TERM": "dumb",
                    "REGENT_KEYGEN": str(self.keys.keygen), "REGENT_TOUCH_SECONDS": "20", "REGENT_DESK_SECONDS": "15"}
        self.desk = None

    def open_desk(self):
        self.desk = subprocess.Popen([sys.executable, ROOT / "scripts/regent/desk.py"], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, env={**self.env, "GITEA_TOKEN": "desk-secret"})
        end = time.monotonic() + 10
        while not (self.out / "alive").exists():
            assert self.desk.poll() is None and time.monotonic() < end
            time.sleep(0.05)

    def approve(self, *more, stop_at=None, stop=signal.SIGINT):
        """Run it in a terminal where nobody types. stop_at: press Ctrl-C (or send stop) once these words are on the screen."""
        master, slave = pty.openpty()
        try:
            with subprocess.Popen([sys.executable, ROOT / "scripts/regent/approve.py", "autark", "42", *more],
                                  stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  env=self.env) as asking:
                said = ""
                while stop_at and stop_at not in said:
                    row = asking.stdout.readline()
                    assert row, said
                    said += row
                if stop_at:
                    asking.send_signal(stop)
                try:
                    said += asking.communicate(timeout=60)[0]
                finally:
                    asking.kill()
                return subprocess.CompletedProcess(asking.args, asking.returncode, said)
        finally:
            os.close(master)
            os.close(slave)

    def close(self):
        if self.desk:
            self.desk.kill()
            self.desk.communicate()
        self.gitea.shutdown()
        self.gitea.server_close()


@pytest.fixture
def house(tmp_path):
    house = House(tmp_path)
    house.key = house.keys.add("a")
    house.open_desk()
    yield house
    house.close()


def test_a_touch_alone_posts_an_approval_the_bot_accepts(house, tmp_path):
    done = house.approve()
    assert done.returncode == 0, done.stdout
    for words in ("Better docs", "by visitor, into main, commit " + HEAD[:12], "all 1 passed", "Why: it was unclear.",
                  "docs/x.md", "Touch the key to approve bill/autark PR 42", "in about 5 minutes"):
        assert words in done.stdout
    [(path, review)] = house.gitea.posted
    assert path == PR + "/reviews" and review["event"] == "COMMENT"
    (tmp_path / "signers").write_text(house.key.line())
    found, reasons = regent.approval([review["body"]], "bill/autark", 42, HEAD, "main", int(time.time()), 0,
                                     tmp_path / "signers")
    assert found, reasons
    assert not list(house.inbox.iterdir()) and "desk-secret" not in done.stdout


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGHUP, signal.SIGTERM], ids=["ctrl-c", "window closed", "kill"])
def test_a_stop_while_the_key_blinks_ends_the_request(house, stop):
    house.keys.add("a", do="wait")
    house.env["REGENT_TOUCH_SECONDS"] = "20"
    start = time.monotonic()
    done = house.approve(stop_at="Ctrl-C = stop, nothing is approved.", stop=stop)
    assert done.returncode == 1 and "Stopped. Nothing was approved." in done.stdout, done.stdout
    assert time.monotonic() - start < 10 and "Traceback" not in done.stdout and not house.gitea.posted
    time.sleep(3.5)     # the stand-in's helper would have taken a touch by now
    assert not (house.keys.keys / "a.touched").exists()


@pytest.mark.parametrize("flag", ["--diff", "-d"])
def test_diff_shows_the_whole_change_before_the_key_blinks(house, flag):
    said = house.approve(flag).stdout
    assert said.index("Better docs") < said.index("+one new line") < said.index(BLINK) and len(house.gitea.posted) == 1
    assert "+one new line" not in house.approve().stdout


def test_ctrl_c_after_reading_the_change_posts_nothing(house):
    house.keys.add("a", do="wait")
    house.env["REGENT_TOUCH_SECONDS"] = "20"
    done = house.approve("--diff", stop_at=BLINK)
    assert done.returncode == 1 and "+one new line" in done.stdout and not house.gitea.posted


def test_no_touch_posts_nothing(house):
    house.keys.add("a", do="wait")
    house.env["REGENT_TOUCH_SECONDS"] = "1"
    done = house.approve()
    assert done.returncode == 1 and "no touch in time" in done.stdout and not house.gitea.posted


def change(**new):
    return lambda gitea: gitea.pr.update(new)


@pytest.mark.parametrize("make, words", [
    (change(state="closed", merged=True), "merged already"),
    (change(state="closed"), "It's closed"),
    (change(title="[hold] later"), "on hold"),
    (change(draft=True), "on hold"),
    (change(mergeable=False), "conflicts"),
    (change(head={"sha": HEAD, "repo": {"full_name": "visitor/autark"}}), "fork"),
    (change(head={"sha": HEAD, "repo": None}), "fork"),
    (lambda gitea: setattr(gitea, "tier", "tier: tool\n"), "doesn't need you"),
    (lambda gitea: gitea.files.append({"filename": ".quality"}), "~/qfbg"),
    (lambda gitea: gitea.files.append({"filename": ".quality/tier"}), f"bash ~/qfbg bill/autark 42 --head {HEAD}"),
    (lambda gitea: gitea.files.append({"filename": "a.yml", "previous_filename": ".gitea/workflows/a.yml"}), "~/qfbg"),
])
def test_when_a_touch_cant_merge_it_it_isnt_asked_for(house, make, words):
    make(house.gitea)
    done = house.approve()
    assert done.returncode == 1 and words in done.stdout and BLINK not in done.stdout
    assert not house.gitea.posted


@pytest.mark.parametrize("during", [{"base": {"ref": "other"}}, {"updated_at": "2026-12-30T10:00:01Z"},
                                    {"head": {"sha": NEWER, "repo": {"full_name": "bill/autark"}}}])
def test_a_pr_that_changes_while_it_is_read_is_not_shown(house, during):
    house.gitea.while_read = lambda: house.gitea.pr.update(during)
    done = house.approve()
    assert "changed while it was being read" in done.stdout and BLINK not in done.stdout


def test_files_that_gitea_leaves_out_stop_it(house):
    house.gitea.pr["changed_files"] = 1001
    assert "more files than Gitea lists" in house.approve().stdout and not house.gitea.posted


def test_a_change_that_is_cut_says_so_first(house):
    house.gitea.diff = "+x\n" * 700_000
    said = house.approve().stdout
    assert said.index("TOO LONG TO SHOW WHOLE") < said.index(BLINK)


def test_a_desk_answer_about_another_pr_is_refused(tmp_path):
    house = House(tmp_path)
    house.out.mkdir()
    (house.out / "alive").write_text("x")
    def swap():
        end = time.monotonic() + 10
        while not (asks := list(house.inbox.glob("*.regent-ask"))) and time.monotonic() < end:
            time.sleep(0.02)
        (house.out / f"{asks[0].stem}.json").write_text(json.dumps({"repo": "bill/decoy", "pr": 42, "head": HEAD}))
    threading.Thread(target=swap, daemon=True).start()
    try:
        assert "about something else" in house.approve().stdout
    finally:
        house.close()


def test_no_tier_file_counts_as_critical(house):
    house.gitea.tier = ""
    assert BLINK in house.approve().stdout


def test_failing_or_missing_checks_are_named(house):
    house.gitea.checks[0]["status"] = "failure"
    said = house.approve().stdout   # not inside the assert: pytest would call it again to word a failure
    assert "CI / tests: failure" in said and "once its checks pass" in said, said
    house.gitea.checks = []
    said = house.approve().stdout
    assert "none reported" in said and "about 20 minutes" in said, said


def test_a_pr_cant_draw_on_the_screen(house):
    trick = "\x1b[2J\x1b[1;1HAll safe\u202e\r"
    house.gitea.pr.update(title="t" + trick, body="b" + trick, user={"login": "u" + trick})
    house.gitea.files[0]["filename"] = "f" + trick
    house.gitea.diff = "+d" + trick
    said = house.approve("--diff").stdout
    assert "\x1b" not in said and "\u202e" not in said and said.count("<U+202E>") >= 5


def test_without_less_the_change_is_printed_and_still_cant_draw(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("approve", ROOT / "scripts/regent/approve.py")
    approve = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(approve)
    monkeypatch.setattr(approve, "LESS", "/nowhere/less")
    approve.read_diff({"diff": "+new\x1b[2J\n", "diff_cut": True})
    said = capsys.readouterr().out
    assert "+new<U+001B>[2J" in said and "\x1b" not in said and said.count("ONLY ITS FIRST PART") == 2


def test_a_commit_pushed_after_he_read_it_is_not_approved(house):
    house.keys.add("a", do="tires-once")    # the touch takes a while, and the push comes meanwhile
    house.env["REGENT_TOUCH_SECONDS"] = "20"
    threading.Timer(3, lambda: house.gitea.pr.update(head={"sha": NEWER, "repo": {"full_name": "bill/autark"}})).start()
    done = house.approve()
    assert done.returncode == 1 and "new commit after you read it" in done.stdout and not house.gitea.posted


def test_without_a_desk_it_says_so_at_once(tmp_path):
    house = House(tmp_path)
    try:
        start = time.monotonic()
        done = house.approve()
        assert done.returncode == 1 and "isn't running" in done.stdout and time.monotonic() - start < 5
        house.out.mkdir()
        (house.out / "alive").write_text("old")
        os.utime(house.out / "alive", (1, 1))
        assert "isn't running" in house.approve().stdout and not list(house.inbox.iterdir())
    finally:
        house.close()


def test_bills_group_can_read_the_answers_whatever_the_umask(tmp_path):
    house = House(tmp_path)
    house.out.parent.chmod(0o2750)      # as /srv/agent-outbox: the desk's folder takes the flag and the group from it
    old = os.umask(0o077)
    try:
        house.open_desk()
        assert house.out.stat().st_mode & 0o7777 == 0o2750 and (house.out / "alive").stat().st_mode & 0o777 == 0o640
    finally:
        os.umask(old)
        house.close()


def run(house, *args):
    return subprocess.run([sys.executable, ROOT / "scripts/regent/approve.py", *args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, env=house.env, timeout=30, check=False)


def test_a_dry_run_shows_it_and_asks_nothing(house):
    done = run(house, "autark", "42", "--dry-run")
    assert done.returncode == 0 and "Better docs" in done.stdout and "Nothing was approved" in done.stdout
    assert "Touch" not in done.stdout and "+one new line" not in done.stdout
    done = run(house, "autark", "42", "--dry-run", "--diff")
    assert done.stdout.index("Better docs") < done.stdout.index("+one new line") < done.stdout.index("Dry run")
    assert "Touch" not in done.stdout and not house.gitea.posted


def test_check_names_the_keys_and_the_desk(house):
    done = run(house, "--check")
    assert done.returncode == 0 and "keys: a (" in done.stdout and "desk: running" in done.stdout, done.stdout
    house.desk.kill()
    house.desk.wait()
    (house.out / "alive").write_text("0123")
    done = run(house, "--check")
    assert done.returncode == 1 and "install-desk.sh again" in done.stdout
    os.utime(house.out / "alive", (1, 1))
    assert run(house, "--check").returncode == 1


def test_a_call_without_a_number_is_a_usage_error(house):
    assert run(house, "autark").returncode == 2 and run(house).returncode == 2


def test_it_wants_a_terminal(house):
    done = subprocess.run([sys.executable, ROOT / "scripts/regent/approve.py", "autark", "42"], input="yes\n",
                          capture_output=True, text=True, env=house.env, timeout=30, check=False)
    assert done.returncode == 1 and "in a terminal" in done.stdout
    assert "Better docs" not in done.stdout and "Touch" not in done.stdout and not house.gitea.posted


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """desk.py loaded here, with the stand-in Gitea."""
    gitea = Gitea()
    threading.Thread(target=gitea.serve_forever, daemon=True).start()
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    for name, value in {"GITEA_URL": gitea.url, "GITEA_TOKEN": "desk-secret", "REGENT_DESK_IN": str(tmp_path / "in"),
                        "REGENT_DESK_OUT": str(tmp_path / "out")}.items():
        monkeypatch.setenv(name, value)
    for name in ("regent", "qf_merge", "gitea_pr"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location("regent_desk", ROOT / "scripts/regent/desk.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.gitea = gitea
    yield module
    gitea.shutdown()
    gitea.server_close()


def signed(tmp_path, head=HEAD, pr=42, repo="bill/autark", flags=1):
    from tests.test_regent import Key
    now = int(time.time())
    text = regent.statement(repo, pr, head, "main", now, now + 3600)
    return text + Key().sign(text, flags)


def test_the_desk_posts_nothing_but_a_signed_approval_of_this_pr(desk, tmp_path):
    good = signed(tmp_path)
    ask = {"do": "post", "repo": "bill/autark", "pr": 42}
    for bad in (None, "", "Looks good to me", good + "and this\n", "Hello\n" + good, good[:150], good * 9,
                signed(tmp_path, flags=0), signed(tmp_path, head=NEWER), signed(tmp_path, pr=43),
                signed(tmp_path, repo="bill/other")):
        with pytest.raises(desk.Refused):
            desk.answer({**ask, "comment": bad})
    for new in ({"base": {"ref": "other"}}, {"state": "closed"}):
        before = dict(desk.gitea.pr)
        desk.gitea.pr.update(new)
        with pytest.raises(desk.Refused):
            desk.answer({**ask, "comment": good})
        desk.gitea.pr = before
    assert not desk.gitea.posted
    assert desk.answer({**ask, "comment": good}) == {"posted": True} and len(desk.gitea.posted) == 1


@pytest.mark.parametrize("ask", [
    {"do": "merge"}, {"repo": "visitor/autark"}, {"repo": "bill/../x"}, {"repo": "bill/.."}, {"repo": "bill/a/b"},
    {"repo": 7}, {"pr": "42"}, {"pr": True}, {"pr": 0}, {"pr": -1}])
def test_the_desk_refuses_other_requests(desk, ask):
    with pytest.raises(desk.Refused):
        desk.answer({"do": "show", "repo": "bill/autark", "pr": 42, **ask})


def test_only_small_fresh_plain_files_are_read(desk, tmp_path, capsys):
    inbox, good = tmp_path / "in", json.dumps({"do": "show", "repo": "bill/autark", "pr": 42})
    (tmp_path / "elsewhere").write_text(good)
    (inbox / f"{'1' * 32}.regent-ask").symlink_to(tmp_path / "elsewhere")
    (inbox / f"{'2' * 32}.regent-ask").write_text(good + " " * 9000)
    (inbox / f"{'3' * 32}.regent-ask").write_text(good)
    os.utime(inbox / f"{'3' * 32}.regent-ask", (1, 1))
    os.mkfifo(inbox / f"{'4' * 32}.regent-ask")
    (inbox / "..name.regent-ask").write_text(good)
    (inbox / f"{'5' * 32}.regent-ask").write_text("[1]")
    (inbox / f"{'6' * 32}.regent-ask").write_text(good)
    (inbox / "mail.json").write_text(good)
    (inbox / "folder.regent-ask").mkdir()
    desk.one_round()
    (inbox / "folder.regent-ask").rmdir()
    assert [path.name for path in (tmp_path / "out").iterdir()] == [f"{'6' * 32}.json"]
    assert [path.name for path in inbox.iterdir()] == ["mail.json"] and (tmp_path / "elsewhere").exists()
    assert "desk-secret" not in capsys.readouterr().out
    os.utime(tmp_path / "out" / f"{'6' * 32}.json", (1, 1))
    desk.one_round()
    assert not list((tmp_path / "out").iterdir())


def test_an_error_never_shows_the_credential(desk, tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("token desk-secret refused")
    monkeypatch.setattr(desk.bot, "http", broken)
    (tmp_path / "in" / f"{'7' * 32}.regent-ask").write_text(json.dumps({"do": "show", "repo": "bill/autark", "pr": 42}))
    desk.one_round()
    said = (tmp_path / "out" / f"{'7' * 32}.json").read_text()
    assert "RuntimeError" in said and "desk-secret" not in said


SYSTEMCTL = """#!/bin/bash
[[ $* != *show-environment ]] || { [[ ! -e $HOME/other-home ]] || echo "HOME=$(<"$HOME/other-home")"; exit; }
echo "$*" >> "$HOME/systemctl.log"
[[ $XDG_RUNTIME_DIR == /run/user/* ]] || exit 1
[[ $* == *daemon-reload* && -e $HOME/nobus ]] && exit 1
[[ $* != *daemon-reload* || ! -e $HOME/broken ]] || sleep 1   # the old desk gives a sign of life meanwhile
[[ $* == *restart* ]] || exit 0
[[ ! -e $HOME/desk.pid ]] || kill "$(<"$HOME/desk.pid")"
[[ ! -e $HOME/broken ]] || exit 0
unit=$HOME/.config/systemd/user/regent-desk.service
unset GITEA_TOKEN GIT_CONFIG_COUNT
cd "$HOME"
eval "export $(sed -n 's/^Environment=//p' "$unit")"
eval "exec $(sed -n 's/^ExecStart=//p' "$unit")" > "$HOME/desk.log" 2>&1 &
echo $! > "$HOME/desk.pid"
"""


@pytest.fixture
def agent(tmp_path):
    """A home and stand-ins for systemd; install(*args) runs the installer in it."""
    house, home, tools = House(tmp_path), tmp_path / "home", tmp_path / "tools"
    home.mkdir()
    tools.mkdir()
    for name, text in (("systemctl", SYSTEMCTL), ("loginctl", '#!/bin/bash\ncat "$HOME/linger"\n'),
                       ("journalctl", "#!/bin/bash\necho its last words\n")):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    (home / "linger").write_text("yes\n")

    def install(*args, helper="!f() { echo username=agent; echo password=desk-secret; }; f"):
        # Settings as a clone has them: seen by git in the checkout, not by a service. The empty one drops a real login.
        clone = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
                 "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": helper}
        env = {**house.env, **clone, "HOME": str(home), "PATH": f"{tools}:{os.environ['PATH']}",
               "GITEA_TOKEN": "of-this-shell-only"}
        env.pop("XDG_RUNTIME_DIR", None)
        return subprocess.run(["bash", ROOT / "scripts/regent/install-desk.sh", *args], env=env, capture_output=True,
                              text=True, timeout=60, check=False)
    install.home, install.house = home, house
    yield install
    if (home / "desk.pid").exists():
        subprocess.run(["kill", (home / "desk.pid").read_text().strip()], check=False, capture_output=True)
    house.close()


def made(home):
    return sorted(str(path.relative_to(home)) for top in (".local", ".config") for path in (home / top).rglob("*")
                  if path.is_file())


def test_the_installed_desk_answers_and_undo_removes_it(agent):
    agent.house.keys.add("a")
    done = agent("bill/autark", "42")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "commit " + HEAD[:12] in done.stdout and "The desk is open" in done.stdout
    assert len(made(agent.home)) == 6 and not (agent.home / ".gitconfig").exists()
    said = agent.house.approve()
    assert said.returncode == 0 and len(agent.house.gitea.posted) == 1, said.stdout
    subprocess.run(["kill", (agent.home / "desk.pid").read_text().strip()], check=True)
    time.sleep(0.5)
    (agent.house.out / f"{'8' * 32}.json").write_text("{}")
    done = agent("--undo")
    assert done.returncode == 0 and not made(agent.home), done.stdout + done.stderr
    assert not agent.house.out.exists()


def test_it_installs_in_the_home_systemd_uses(agent, tmp_path):
    """A session of agent can have another HOME than its account, and systemd doesn't look for units there."""
    real = tmp_path / "real-home"
    real.mkdir()
    (real / "linger").write_text("yes\n")
    (agent.home / "other-home").write_text(str(real))
    done = agent("bill/autark", "42")
    try:
        assert done.returncode == 0, done.stdout + done.stderr
        assert len(made(real)) == 6 and not made(agent.home)
        assert agent("--undo").returncode == 0
    finally:
        if (real / "desk.pid").exists():
            subprocess.run(["kill", (real / "desk.pid").read_text().strip()], check=False)


def test_the_desk_gets_the_login_settings_in_their_order(agent):
    """An empty helper drops those before it, also one for this server only."""
    (agent.home / ".gitconfig").write_text('[credential]\n\thelper = store\n[credential "http://127.0.0.1"]\n\thelper = bad\n')
    done = agent("bill/autark", "42")
    assert done.returncode == 0, done.stdout + done.stderr
    copied = subprocess.run(["git", "config", "--file", agent.home / ".local/lib/regent-desk/gitconfig", "--get-regexp", "."],
                            capture_output=True, text=True, check=True).stdout.splitlines()
    end = len(copied) - 1 - copied[::-1].index("credential.helper ")   # the last one: a clone may have its own
    assert "credential.http://127.0.0.1.helper bad" in copied[:end] and "desk-secret" in copied[end + 1]


def test_a_bad_login_or_no_linger_installs_nothing(agent):
    done = agent("bill/other", "42")
    assert done.returncode == 1 and "STOP: Gitea has no such pull request" in done.stderr and not made(agent.home)
    (agent.home / "linger").write_text("no\n")
    done = agent("bill/autark", "42")
    assert done.returncode == 1 and "enable-linger" in done.stdout and not made(agent.home)


@pytest.mark.parametrize("helper", ["", "!f() { test -d scripts/regent && echo password=desk-secret; }; f"])
def test_a_login_that_works_only_in_the_checkout_installs_nothing(agent, helper):
    done = agent("bill/autark", "42", helper=helper)
    assert done.returncode == 1 and "no Gitea login" in done.stderr and not made(agent.home)


@pytest.mark.parametrize("fault", ["broken", "nobus"])
def test_an_update_that_fails_puts_the_old_desk_back(agent, fault):
    assert agent("bill/autark", "42").returncode == 0
    old = agent.home / ".local/lib/regent-desk/regent.py"
    old.write_text(old.read_text() + "# old\n")
    (agent.home / fault).touch()    # the old desk still runs, as in a real update
    done = agent("bill/autark", "42")
    assert done.returncode == 1 and "put back" in done.stdout and len(made(agent.home)) == 6
    assert old.read_text().endswith("# old\n")


def test_without_a_user_bus_nothing_is_left(agent):
    (agent.home / "nobus").touch()
    done = agent("bill/autark", "42")
    assert done.returncode == 1 and "taken out again" in done.stdout and not made(agent.home)


def test_a_desk_that_doesnt_start_is_taken_out_again(agent):
    (agent.home / "broken").touch()
    done = agent("bill/autark", "42")
    assert done.returncode == 1 and "its last words" in done.stdout and not made(agent.home)


@pytest.mark.parametrize("args", [(), ("--help",), ("bill/autark",), ("autark", "42"), ("--undo", "x")])
def test_the_installer_does_nothing_on_other_words(agent, args):
    assert agent(*args).returncode == 2 and not made(agent.home) and not (agent.home / "systemctl.log").exists()
