"""just approvals from the list to the posted approvals: the real scripts in a terminal, the real desk, a stand-in Gitea
and key."""

import json
import os
import pty
import shlex
import signal
import subprocess
import sys
import threading
import time

import pytest

from tests.test_approve import HEAD, NEWER, ROOT, House
from tests.test_regent import NOW, Key, regent

THIRD = "c" * 40


def another(gitea, repo, number, title, head=THIRD, **more):
    """One more open pull request, like the first one but for what is given."""
    row = {**gitea.pr, "repo": repo, "number": number, "title": title, "html_url": f"{gitea.url}/{repo}/pulls/{number}",
           "head": {"sha": head, "repo": {"full_name": repo}}, "files": list(gitea.files), "reviews": [], **more}
    gitea.more.append(row)
    return row


@pytest.fixture
def house(tmp_path):
    house = House(tmp_path)
    house.key = house.keys.add("a")
    (tmp_path / "repos").write_text("# governed\nautark\nspore   # a note\n")
    house.list = tmp_path / "state/list.json"
    house.env.update(QF_MERGE_REPOS=str(tmp_path / "repos"), REGENT_LIST=str(house.list))
    house.open_desk()
    house.other = another(house.gitea, "bill/spore", 7, "Second change")

    def run(*args, stop_at=None, terminal=True):
        master, slave = pty.openpty()
        try:
            with subprocess.Popen([sys.executable, ROOT / "scripts/regent/approvals.py", *args],
                                  stdin=slave if terminal else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, env=house.env) as asking:
                said = ""
                while stop_at and stop_at not in said:
                    row = asking.stdout.readline()
                    assert row, said
                    said += row
                if stop_at:
                    asking.send_signal(signal.SIGINT)
                try:
                    said += asking.communicate(timeout=60)[0]
                finally:
                    asking.kill()
                return subprocess.CompletedProcess(asking.args, asking.returncode, said)
        finally:
            os.close(master)
            os.close(slave)
    house.run = run
    yield house
    house.close()


def posted(house):
    return [path.split("/repos/")[1].removesuffix("/reviews") for path, _ in house.gitea.posted]


def test_one_touch_approves_all_and_the_bot_accepts_each(house, tmp_path):
    said = house.run().stdout
    for words in ("Waiting for your touch: 2", "1. bill/autark #42: Better docs", "2. bill/spore #7: Second change",
                  "Why: it was unclear.", HEAD[:12], THIRD[:12], "/bill/spore/pulls/7/files",
                  f"\n  just -f {shlex.quote(str(ROOT / 'justfile'))} approvals --touch\n"):
        assert words in said
    assert "ONCE" not in said and not house.gitea.posted
    done = house.run("--touch")
    assert done.returncode == 0 and "Touch the key ONCE to approve these 2." in done.stdout, done.stdout
    assert posted(house) == ["bill/autark/pulls/42", "bill/spore/pulls/7"]
    [first, second] = [review["body"] for _, review in house.gitea.posted]
    assert first == second and done.stdout.count("Approved: ") == 2 and "desk-secret" not in done.stdout
    (tmp_path / "signers").write_text(house.key.line())
    now = int(time.time())
    for row in (("bill/autark", 42, HEAD, "main"), ("bill/spore", 7, THIRD, "main")):
        assert regent.approval([first], *row, now, 0, tmp_path / "signers")[0]
        assert not regent.approval([first], *row, now + 7300, 0, tmp_path / "signers")[0]
    assert not regent.approval([first], "bill/spore", 7, HEAD, "main", now, 0, tmp_path / "signers")[0]


def test_without_a_list_nothing_is_asked(house):
    for text in (None, "{", "[]", "[[1]]"):
        if text:
            house.list.parent.mkdir(exist_ok=True)
            house.list.write_text(text)
        done = house.run("--touch")
        assert done.returncode == 1 and "There is no list to approve" in done.stdout and "ONCE" not in done.stdout
        assert f"\n  just -f {shlex.quote(str(ROOT / 'justfile'))} approvals\n" in done.stdout


def test_only_what_he_saw_is_approved(house):
    house.run()
    house.gitea.pr["head"] = {"sha": NEWER, "repo": {"full_name": "bill/autark"}}
    another(house.gitea, "bill/spore", 8, "Came later")
    done = house.run("--touch")
    assert "LEFT OUT bill/autark #42: it changed after you read it" in done.stdout
    assert "LEFT OUT bill/spore #8: it's new since your list" in done.stdout
    assert posted(house) == ["bill/spore/pulls/7"] and "approve this one" in done.stdout


def test_a_new_base_counts_as_changed_and_a_closed_one_is_left_out(house):
    house.run()
    house.gitea.pr["base"] = {"ref": "other"}
    house.other["state"] = "closed"
    done = house.run("--touch")
    assert done.returncode == 1 and done.stdout.count("LEFT OUT") == 2 and "Nothing is left" in done.stdout
    assert "it changed after" in done.stdout and "closed or merged" in done.stdout and not house.gitea.posted


def test_skip_takes_the_numbers_of_his_list(house):
    house.run()
    done = house.run("--touch", "--skip", "3,1")
    assert done.returncode == 1 and "no number 3" in done.stdout and not house.gitea.posted
    done = house.run("--touch", "--skip", "1")
    assert done.returncode == 0 and "LEFT OUT bill/autark #42: you skipped it" in done.stdout
    assert posted(house) == ["bill/spore/pulls/7"]
    assert house.run("--skip", "1").returncode == 2 and house.run("--touch", "--skip", "x").returncode == 2


def test_every_skip_counts_when_it_is_given_twice(house):
    house.run()
    done = house.run("--touch", "--skip", "1", "-s", "2")
    assert done.stdout.count("you skipped it") == 2 and "Nothing is left" in done.stdout
    assert done.returncode == 1 and not house.gitea.posted


def test_a_dry_run_shows_what_a_touch_would_approve(house):
    house.run()
    done = house.run("--touch", "--dry-run", "--skip", "2", terminal=False)
    assert done.returncode == 0 and "would blink once for 1. Nothing was approved" in done.stdout
    assert "LEFT OUT bill/spore #7" in done.stdout and "ONCE" not in done.stdout and not house.gitea.posted
    assert house.run("--dry-run").returncode == 2
    done = house.run("--check")
    assert done.returncode == 0 and "keys: a (" in done.stdout and "desk: running" in done.stdout


def test_no_touch_and_ctrl_c_post_nothing(house):
    house.keys.add("a", do="wait")
    house.run()
    house.env["REGENT_TOUCH_SECONDS"] = "1"
    done = house.run("--touch")
    assert done.returncode == 1 and "no touch in time" in done.stdout
    house.env["REGENT_TOUCH_SECONDS"] = "20"
    done = house.run("--touch", stop_at="ONCE")
    assert done.returncode == 1 and "Stopped" in done.stdout and "Traceback" not in done.stdout
    assert not house.gitea.posted


def test_a_session_can_look_but_not_change_his_list_or_approve(house):
    house.run()
    before = house.list.read_text()
    another(house.gitea, "bill/spore", 8, "Came later")
    done = house.run(terminal=False)
    assert done.returncode == 0 and "Came later" in done.stdout and house.list.read_text() == before
    done = house.run("--touch", terminal=False)
    assert done.returncode == 1 and "in a terminal" in done.stdout and "ONCE" not in done.stdout


def test_a_push_during_the_touch_stops_only_that_one(house):
    house.run()
    house.keys.add("a", do="tires-once")    # the touch takes over 5 seconds, and the push comes meanwhile
    house.env["REGENT_TOUCH_SECONDS"] = "20"

    def push():
        end = time.monotonic() + 20
        while time.monotonic() < end and not (house.keys.keys / "a.asked").exists():
            time.sleep(0.05)
        house.gitea.pr["head"] = {"sha": NEWER, "repo": {"full_name": "bill/autark"}}
    threading.Thread(target=push, daemon=True).start()
    done = house.run("--touch")
    assert done.returncode == 1 and "NOT approved: bill/autark #42: The pull request got a new commit" in done.stdout
    assert "Approved: bill/spore #7" in done.stdout and posted(house) == ["bill/spore/pulls/7"]


@pytest.mark.parametrize("change, words", [
    ({"mergeable": False}, "Not ready for you yet:\n  bill/spore #7: It has conflicts"),
    ({"base": {"ref": "side"}}, "bill/spore #7: It goes into side, not into main"),
    ({"head": {"sha": THIRD, "repo": None}}, "bill/spore #7: It comes from a copy"),
    ({"changed_files": 9999}, "bill/spore #7: it couldn't be read: It changes more files"),
    ({"files": [{"filename": ".quality/tier", "additions": 1, "deletions": 0}]},
     f"bash ~/qfbg bill/spore 7 --head {THIRD}"),
    ({"title": "[hold] later"}, None), ({"repo": "bill/ungoverned"}, None)])
def test_what_a_touch_cant_merge_is_not_offered(house, change, words):
    house.other.update(change)
    said = house.run().stdout
    assert "Waiting for your touch: 1" in said and json.loads(house.list.read_text()) == [["bill/autark", 42, HEAD, "main"]]
    assert words in said if words else "#7" not in said


def test_failing_checks_and_tool_projects_are_not_offered(house):
    house.gitea.checks[0]["status"] = "pending"
    said = house.run().stdout
    assert "Waiting for your touch: 0" in said and "#42: checks: CI / tests: pending" in said
    house.gitea.tier = "tier: tool\n"
    assert "#42" not in house.run().stdout


def test_a_protected_change_in_a_tool_project_still_needs_him(house):
    house.gitea.tier = "tier: tool\n"
    house.other["files"] = [{"filename": ".gitea/workflows/a.yml", "additions": 1, "deletions": 0}]
    said = house.run().stdout
    assert "bash ~/qfbg bill/spore 7" in said and "#42" not in said


def review(login="bill", state="APPROVED", commit=THIRD, body="", at="2026-12-30T10:00:00Z", ident=1):
    return {"user": {"login": login}, "state": state, "commit_id": commit, "body": body, "submitted_at": at, "id": ident}


@pytest.mark.parametrize("reviews, how", [
    ([review()], "on the web page"), ([review(commit=NEWER)], None), ([review(login="visitor")], None),
    ([review(), review(state="REQUEST_CHANGES", at="2026-12-30T11:00:00Z", ident=2)], None),
    ([{**review(), "dismissed": True}], None),
    ("signed", "with your key"), ("signed for the commit before", None), ("changes asked after it", None)])
def test_what_is_approved_already_is_named_and_not_offered(house, reviews, how):
    if isinstance(reviews, str):
        issued = int(time.time()) - 60
        text = regent.list_statement([("bill/autark", 42, NEWER, "main"),
                                      ("bill/spore", 7, NEWER if "before" in reviews else THIRD, "main")],
                                     issued, issued + 3600)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        asked = [review(state="REQUEST_CHANGES", at=now, ident=2)] if "asked" in reviews else []
        reviews = [review("agent-bot", "COMMENT", body=text + Key().sign(text)), *asked]
    house.other["reviews"] = reviews
    said = house.run().stdout
    assert f"Waiting for your touch: {1 if how else 2}" in said
    assert not how or f"Approved already, the merge bot has them:\n  bill/spore #7: {how}" in said


@pytest.mark.parametrize("change, words", [
    ({"mergeable": False}, "Not ready for you yet:\n  bill/spore #7: It has conflicts"),
    ({"base": {"ref": "side"}}, "bill/spore #7: It goes into side"),
    ({"head": {"sha": THIRD, "repo": None}}, "bill/spore #7: It comes from a copy")])
def test_an_approved_one_the_bot_cant_merge_says_why(house, change, words):
    house.other.update(change, reviews=[review()])
    said = house.run().stdout
    assert words in said and "Approved already" not in said


def test_an_approved_one_says_that_it_waits_for_checks(house):
    house.other["reviews"] = [review()]
    house.gitea.checks[0]["status"] = "pending"
    assert "#7: on the web page, but it waits for its checks: CI / tests: pending" in house.run().stdout


@pytest.mark.parametrize("life, flags, sign", [(200_000, 1, True), (3600, 0, True), (3600, 1, False)])
def test_a_comment_that_only_looks_like_an_approval_hides_nothing(house, life, flags, sign):
    now = int(time.time()) - 60
    text = regent.statement("bill/spore", 7, THIRD, "main", now, now + 3600).replace(str(now + 3600), str(now + life))
    house.other["reviews"] = [review("visitor", "COMMENT", body=text + (Key().sign(text, flags) if sign else ""))]
    assert "Waiting for your touch: 2" in house.run().stdout


def test_a_deleted_account_or_a_team_or_a_missing_count_stops_nothing(house):
    house.other.update(user=None, reviews=[{**review(state="REQUEST_REVIEW"), "user": None}],
                       files=[{"filename": "bin.dat", "additions": None, "deletions": None}])
    said = house.run().stdout
    assert "Waiting for your touch: 2" in said and "by (nobody)" in said and "files: 1 (+0 -0)" in said


def test_a_protected_pr_he_approved_keeps_its_command(house):
    house.other.update(files=[{"filename": ".quality/tier", "additions": 1, "deletions": 0}], reviews=[review()])
    assert "bash ~/qfbg bill/spore 7" in house.run().stdout


def test_one_touch_takes_twenty_and_names_the_rest(house):
    for number in range(100, 120):
        another(house.gitea, "bill/spore", number, f"Number {number}")
    assert "Waiting for your touch: 22" in house.run().stdout
    done = house.run("--touch")
    assert done.returncode == 0 and done.stdout.count("one touch takes 20") == 2 and len(house.gitea.posted) == 20


def test_a_project_the_desk_cant_read_is_named(house, tmp_path):
    (tmp_path / "repos").write_text("autark\nspore\nhidden\n")
    said = house.run().stdout
    assert "Waiting for your touch: 2" in said and "NOT LOOKED AT" in said and "bill/hidden: Gitea has no such" in said


def test_without_a_desk_it_says_so_once(house):
    house.desk.kill()
    house.desk.wait()
    os.utime(house.out / "alive", (1, 1))
    done = house.run()
    assert done.returncode == 1 and done.stdout.count("isn't running") == 1 and "projects" not in done.stdout


def test_a_title_cant_draw_on_the_screen(house):
    trick = "\x1b[2J\u202e\r"
    house.other.update(title="t" + trick, body="b" + trick, user={"login": "u" + trick})
    said = house.run().stdout
    assert "\x1b" not in said and "\u202e" not in said and said.count("<U+202E>") == 3


def test_an_older_desk_is_named(house, tmp_path):
    house.desk.kill()
    house.desk.wait()
    old = tmp_path / "desk.py"
    old.write_text((ROOT / "scripts/regent/desk.py").read_text().replace('== "open"', '== "never"')    # as before 12-31

                   .replace("HERE = Path(__file__).resolve().parent", f"HERE = Path({str(ROOT / 'scripts/regent')!r})"))
    house.desk = subprocess.Popen([sys.executable, old], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  env={**house.env, "GITEA_TOKEN": "desk-secret"})
    done = house.run()
    assert done.returncode == 1 and "older than this command" in done.stdout


# The statement itself, as the bot reads it.
ROWS = [("bill/autark", 42, HEAD, "main"), ("bill/spore", 7, THIRD, "release/1.0")]


@pytest.fixture
def signers(tmp_path):
    key = Key()
    (tmp_path / "signers").write_text(key.line())
    return key, tmp_path / "signers"


@pytest.mark.parametrize("wrong, why", [
    (("bill/autark", 43, HEAD, "main"), "another pr"), (("bill/autark", 42, THIRD, "main"), "another head"),
    (("bill/spore", 7, THIRD, "main"), "another base"), (("bill/spore", 42, HEAD, "main"), "another"),
    (("bill/other", 42, HEAD, "main"), "another repo")])
def test_a_list_counts_only_for_its_own_rows(signers, wrong, why):
    key, path = signers
    text = regent.list_statement(ROWS, NOW - 10, NOW + 600)
    body = text + key.sign(text)
    for row in ROWS:
        assert regent.approval([body], *row, NOW, 0, path)[0]
    found, reasons = regent.approval([body], *wrong, NOW, 0, path)
    assert not found and why in reasons[0]


def test_a_list_needs_the_touch_the_time_and_every_byte(signers):
    key, path = signers
    text = regent.list_statement(ROWS, NOW - 10, NOW + 600)
    good = text + key.sign(text)
    more = text.replace("issued:", f"approve: bill/other 1 {HEAD} main\nissued:")
    for body in (text + key.sign(text, 0), more + key.sign(text), text + "also this\n" + key.sign(text), good + "x",
                 good.replace("v2", "v1"), good.replace("v2", "v3"), text + Key().sign(text), text):
        assert not regent.approval([body], *ROWS[0], NOW, 0, path)[0]
    assert not regent.approval([good], *ROWS[0], NOW + 600, 0, path)[0]
    assert not regent.approval([good], *ROWS[0], NOW, NOW - 10, path)[0]


@pytest.mark.parametrize("rows", [
    [], ROWS + [ROWS[0]], ROWS + [("bill/autark", 42, THIRD, "main")], [("bill/a", 1, HEAD, "main\nissued: 1")],
    [("bill/a", 1, HEAD, "a b")], [("bill/a", 1, HEAD[:12], "main")], [("bill/a", n, HEAD, "main") for n in range(1, 22)],
    [("bill/a", n, HEAD, "b" * 200) for n in range(1, 21)]])
def test_a_bad_list_is_never_signed(rows):
    with pytest.raises(regent.Invalid):
        regent.list_statement(rows, NOW, NOW + 600)
