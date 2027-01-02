"""scripts/regent/sign.py and enroll.sh with a stand-in ssh-keygen that signs like a security key."""

import fcntl
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.test_regent import Key, regent

ROOT = Path(__file__).resolve().parents[1]
REPO, PR, HEAD = "bill/autark", 42, "a" * 40
# Reads the statement, then does what the file named after the key says: sign, refuse or wait.
KEYGEN = """#!{python}
import json, sys, time
sys.path.insert(0, {root!r})
key = sys.argv[sys.argv.index("-f") + 1]
plan = json.load(open(key if __import__("os").path.exists(key) else key + ".plan"))
text = sys.stdin.read()
if plan["do"] == "wait":   # like ssh-keygen, which leaves the waiting to a helper of its own
    import subprocess
    subprocess.run(["sh", "-c", "sleep 3; touch " + key + ".touched"])
if plan["do"] in ("tires", "tires-once"):   # a real key stops waiting by itself, and OpenSSH calls that a passphrase
    asked = open(key + ".asked", "a+")
    asked.write("x")
    asked.seek(0)
    if plan["do"] == "tires" or asked.read() == "x":
        time.sleep(5.2)
        sys.exit("Signing (stdin) failed: incorrect passphrase supplied to decrypt private key")
if plan["do"] == "pin":
    sys.exit("Signing (stdin) failed: incorrect passphrase supplied to decrypt private key")
if plan["do"] == "refuse":
    sys.exit("Couldn't sign message: device not found")
from tests.test_regent import Key, ed25519
signer = Key(plan["application"].encode())
signer.secret = ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(plan["secret"]))
signer.blob = bytes.fromhex(plan["blob"])
print(signer.sign(text, plan["flags"]), end="")
"""


class Desk:
    def __init__(self, tmp_path):
        self.keys, self.out = tmp_path / "keys", tmp_path / "comment"
        self.keys.mkdir()
        self.keygen = tmp_path / "keygen"
        self.keygen.write_text(KEYGEN.format(python=sys.executable, root=str(ROOT)))
        self.keygen.chmod(0o755)

    def add(self, name, do="sign", flags=1, application=b"ssh:qf-approve"):
        key = Key(application)
        (self.keys / f"{name}.pub").write_text(key.line().split(" ", 2)[2])
        (self.keys / f"{name}.plan").write_text(json.dumps({
            "do": do, "flags": flags, "application": application.decode(), "blob": key.blob.hex(),
            "secret": key.secret.private_bytes_raw().hex()}))
        return key

    def sign(self, *more, head=HEAD, seconds="5", checkout=("--no-checkout",)):
        env = {**os.environ, "REGENT_KEYS": str(self.keys), "REGENT_KEYGEN": str(self.keygen),
               "REGENT_TOUCH_SECONDS": seconds}
        return subprocess.run([sys.executable, ROOT / "scripts/regent/sign.py", REPO, str(PR), head, "--out", self.out,
                               *checkout, *more], env=env, capture_output=True, text=True, timeout=60, check=False)


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


@pytest.fixture
def sign(desk, monkeypatch):
    spec = importlib.util.spec_from_file_location("sign", ROOT / "scripts/regent/sign.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "KEYGEN", str(desk.keygen))
    return module


def test_ctrl_c_while_the_request_starts_ends_it(desk, sign, monkeypatch):
    desk.add("a", do="wait")
    start, begun = subprocess.Popen, []

    def interrupted(*args, **more):
        begun.append(start(*args, **more))
        os.kill(os.getpid(), signal.SIGINT)
        return begun[0]

    monkeypatch.setattr(sign.subprocess, "Popen", interrupted)
    with pytest.raises(KeyboardInterrupt):
        sign.ask(desk.keys / "a", "text", regent, 20)
    assert begun[0].poll() == -signal.SIGKILL
    assert signal.SIGINT not in signal.pthread_sigmask(signal.SIG_BLOCK, ())


def test_ctrl_c_works_after_a_request_that_could_not_start(desk, sign, monkeypatch):
    monkeypatch.setattr(sign, "KEYGEN", str(desk.keys / "missing"))
    with pytest.raises(FileNotFoundError):
        sign.ask(desk.keys / "a", "text", regent, 20)
    assert signal.SIGINT not in signal.pthread_sigmask(signal.SIG_BLOCK, ())


def test_one_touch_makes_a_comment_the_bot_accepts(desk, tmp_path):
    key = desk.add("a")
    done = desk.sign()
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.startswith(f"Touch the key to approve {REPO} PR {PR}, commit {HEAD[:12]}, into main.")
    (tmp_path / "signers").write_text(key.line())
    now = int(time.time())
    ask = dict(now=now, after=0, signers=tmp_path / "signers")
    assert regent.approval([desk.out.read_text()], REPO, PR, HEAD, "main", **ask)[0]
    assert not regent.approval([desk.out.read_text()], REPO, PR, HEAD, "main", **{**ask, "now": now + 3700})[0]


@pytest.fixture
def clone(tmp_path):
    """A checkout with origin/main and a branch; commit(FILE) returns the head after adding FILE to the branch."""
    folder = tmp_path / "clone"
    def git(*args):
        return subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                              capture_output=True, text=True).stdout.strip()
    def commit(name):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("x")
        git("add", "-A")
        git("commit", "-qm", name)
        return git("rev-parse", "HEAD")
    folder.mkdir()
    git("init", "-q", "-b", "main")
    commit(".gitea/workflows/old.yml")     # on main already, so not the PR's doing
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    commit.folder, commit.git = folder, git
    return commit


@pytest.mark.parametrize("name", [".gitea/workflows/ci.yml", ".github/workflows/a.yml", ".quality/tier",
                                  "docs/quality-framework/PLAN.md"])
def test_a_protected_file_never_reaches_the_key(desk, clone, name):
    desk.add("a")
    clone("README.md")
    done = desk.sign(head=clone(name), checkout=("--checkout", clone.folder))
    assert done.returncode == 2 and not desk.out.exists()
    assert name in done.stdout and "qfbg" in done.stdout and "Touch" not in done.stdout


def test_a_protected_file_that_is_moved_away_counts_too(desk, clone):
    desk.add("a")
    clone.git("mv", ".gitea/workflows/old.yml", "old.yml")
    clone.git("commit", "-qm", "move")
    done = desk.sign(head=clone.git("rev-parse", "HEAD"), checkout=("--checkout", clone.folder))
    assert done.returncode == 2 and ".gitea/workflows/old.yml" in done.stdout


def test_other_files_are_signed(desk, clone):
    desk.add("a")
    done = desk.sign(head=clone("docs/a.md"), checkout=("--checkout", clone.folder))
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_commit_or_base_that_isnt_there_is_not_signed(desk, clone):
    desk.add("a")
    head = clone("docs/a.md")
    for more, commit in (([], HEAD), (["--base", "trunk"], head)):
        done = desk.sign(*more, head=commit, checkout=("--checkout", clone.folder))
        assert done.returncode == 2 and "fetch" in done.stdout and "Touch" not in done.stdout


def test_leaving_the_check_out_takes_a_word(desk):
    desk.add("a")
    done = desk.sign(checkout=())
    assert done.returncode == 2 and "--checkout" in done.stderr and not desk.out.exists()


def test_the_key_that_is_plugged_in_is_found(desk):
    desk.add("a", do="refuse")
    desk.add("b")
    done = desk.sign()
    assert done.returncode == 0 and "Signed with b." in done.stdout


def test_no_key_plugged_in_says_so(desk):
    desk.add("a", do="refuse")
    desk.add("b", do="refuse")
    done = desk.sign()
    assert done.returncode == 1 and done.stdout.count("device not found") == 2 and not desk.out.exists()


def test_no_touch_gives_up_in_time_and_doesnt_try_the_next_key(desk):
    desk.add("a", do="wait")
    desk.add("b")
    start = time.monotonic()
    done = desk.sign(seconds="1")
    assert done.returncode == 1 and "a: no touch in time" in done.stdout and time.monotonic() - start < 10
    assert not desk.out.exists()
    time.sleep(4)   # nothing may be left behind that still takes a touch
    assert not (desk.keys / "a.touched").exists()


def test_a_key_that_stops_waiting_is_asked_again(desk):
    desk.add("a", do="tires-once")
    done = desk.sign(seconds="20")
    assert done.returncode == 0 and "Signed with a." in done.stdout, done.stdout + done.stderr


def test_a_key_that_stopped_waiting_is_called_a_missed_touch(desk):
    desk.add("a", do="tires")
    start = time.monotonic()
    done = desk.sign(seconds="6")
    assert done.returncode == 1 and "a: no touch in time" in done.stdout and time.monotonic() - start < 10
    assert not desk.out.exists()


def test_with_both_keys_plugged_in_the_second_gets_its_turn(desk):
    desk.add("a", do="tires")
    desk.add("b")
    done = desk.sign(seconds="12")
    assert done.returncode == 0 and "Signed with b." in done.stdout, done.stdout + done.stderr


def test_a_key_that_wants_its_pin_says_so_at_once(desk):
    desk.add("a", do="pin")
    start = time.monotonic()
    done = desk.sign(seconds="20")
    assert done.returncode == 1 and "a: the key wants its PIN" in done.stdout and time.monotonic() - start < 5


@pytest.mark.parametrize("kind, why", [({"flags": 0}, "the key wasn't touched"),
                                       ({"application": b"ssh:qf-recheck"}, "isn't an approval key")])
def test_a_signature_the_bot_would_refuse_is_never_written(desk, kind, why):
    desk.add("a", **kind)
    done = desk.sign()
    assert done.returncode == 1 and why in done.stdout and not desk.out.exists()


@pytest.mark.parametrize("more, head", [((), "a" * 12), (("--base", "main\nhead: x"), HEAD)])
def test_a_short_commit_or_an_odd_field_never_reaches_the_key(desk, more, head):
    desk.add("a")
    done = desk.sign(*more, head=head)
    assert done.returncode == 2 and "Touch" not in done.stdout


def test_the_branch_it_goes_into_is_named(desk):
    desk.add("a")
    assert "into release." in desk.sign("--base", "release").stdout


def test_two_requests_never_wait_for_the_same_touch(desk):
    desk.add("a")
    with (desk.keys / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = desk.sign()
    assert done.returncode == 1 and "another approval is waiting" in done.stdout and "Touch" not in done.stdout


def test_without_keys_it_points_to_the_docs(desk):
    done = desk.sign()
    assert done.returncode == 1 and "docs/regent.md" in done.stdout


def enroll(tmp_path, *args, broken=False):
    fake = tmp_path / "make"
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$0.args"\nf=${@: -1}\n'
                    f'echo handle > "$f"\necho "{"junk" if broken else Key().line().split(" ", 2)[2].strip()}" > "$f.pub"\n')
    fake.chmod(0o755)
    env = {**os.environ, "REGENT_KEYS": str(tmp_path / "keys"), "REGENT_KEYGEN": str(fake)}
    return subprocess.run(["bash", ROOT / "scripts/regent/enroll.sh", *args], env=env, capture_output=True, text=True,
                          check=False)


def test_enrolling_shows_the_fingerprint_and_never_overwrites(tmp_path):
    done = enroll(tmp_path, "a")
    assert done.returncode == 0, done.stderr
    assert "OK key a is ready: SHA256:" in done.stdout
    asked = (tmp_path / "make.args").read_text().split("\n")
    assert "application=ssh:qf-approve" in asked and "ed25519-sk" in asked
    before = (tmp_path / "keys/a").stat().st_mtime_ns
    again = enroll(tmp_path, "a")
    assert again.returncode == 1 and "STOP" in again.stdout and (tmp_path / "keys/a").stat().st_mtime_ns == before


def test_enrolling_says_touch_before_it_waits_and_fails_on_a_bad_key_file(tmp_path):
    done = enroll(tmp_path, "a", broken=True)
    assert "touch the key when it blinks" in done.stdout
    assert done.returncode != 0 and "OK" not in done.stdout


@pytest.mark.parametrize("args", [(), ("../x",), ("ab",)])
def test_enrolling_wants_one_letter(tmp_path, args):
    assert enroll(tmp_path, *args).returncode == 2 and not (tmp_path / "keys").exists()


SUDO = """#!/bin/bash
echo "$*" >> "{log}"
if [[ $1 == install ]]; then shift; while [[ $1 == -o || $1 == -g ]]; do shift 2; done; exec install "$@"; fi
exec "$@"
"""


@pytest.fixture
def host(desk, tmp_path):
    """A merge bot folder, a settings file and a sudo that only writes down what it is asked."""
    bot, tools, settings = tmp_path / "bot", tmp_path / "bin", tmp_path / "settings"
    bot.mkdir(), tools.mkdir()
    (bot / "regent.py").touch()
    settings.write_text("TELEGRAM_BOT_TOKEN='12:abc'\nTELEGRAM_CHAT_ID=77\n")
    (tools / "sudo").write_text(SUDO.format(log=tmp_path / "sudo.log"))
    (tools / "sudo").chmod(0o755)
    (tools / "id").write_text("#!/bin/sh\necho 1000\n")   # CI runs as root, which the installer refuses
    (tools / "id").chmod(0o755)
    env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "REGENT_KEYS": str(desk.keys),
           "REGENT_KEYGEN": str(desk.keygen), "REGENT_BOT_FOLDER": str(bot), "REGENT_SETTINGS": str(settings),
           "REGENT_TOUCH_SECONDS": "5"}

    def run(*args):
        done = subprocess.run(["bash", ROOT / "scripts/regent/install-bot.sh", *args], env=env, input="\n" * 5,
                              capture_output=True, text=True, timeout=60, check=False)
        assert "12:abc" not in done.stdout + done.stderr
        return done

    run.bot, run.settings, run.log = bot, settings, tmp_path / "sudo.log"
    return run


def entry(desk, name, **more):
    """A key entry as enroll.sh leaves it; the plan travels in the handle file, which the installer copies."""
    key = desk.add(name, **more)
    (desk.keys / name).write_text((desk.keys / f"{name}.plan").read_text())
    return key


def test_the_installer_switches_it_on_for_the_keys_that_answered(desk, host):
    first, second = entry(desk, "a"), entry(desk, "b")
    done = host("a", "b")
    assert done.returncode == 0, done.stdout + done.stderr
    listed = (host.bot / "regent.allowed_signers").read_text()
    regent.check_signers(listed)
    assert [line.split()[3] for line in listed.splitlines()] == [key.line().split()[3] for key in (first, second)]
    assert (host.bot / "regent-telegram").read_text() == "12:abc 77\n"
    assert (host.bot / "regent-telegram").stat().st_mode & 0o777 == 0o600
    assert "12:abc" not in host.log.read_text()   # a command line is visible to everyone
    assert host("--undo").returncode == 0
    assert [path.name for path in host.bot.iterdir()] == ["regent.py"]


def test_the_installer_says_when_approvals_are_paused(desk, host):
    entry(desk, "a")
    (host.bot / "regent.off").touch()
    done = host("a")
    assert done.returncode == 0 and "PAUSED" in done.stdout and "are on" not in done.stdout
    assert (host.bot / "regent.off").exists() and (host.bot / "regent.allowed_signers").exists()


@pytest.mark.parametrize("args, plan, why", [
    (("a", "b"), {}, "no key entry 'b'"), (("a", "a"), {}, "named twice"), (("a",), {"do": "refuse"}, "didn't sign"),
    (("a",), {"flags": 0}, "didn't sign"), (("../a",), {}, "no key entry")])
def test_a_key_that_doesnt_answer_installs_nothing(desk, host, args, plan, why):
    entry(desk, "a", **plan)
    done = host(*args)
    assert done.returncode == 1 and why in done.stdout and not host.log.exists()


def test_a_list_that_arrives_wrong_is_taken_out_again(desk, host):
    entry(desk, "a")
    tool = host.bot.parent / "bin/sudo"
    tool.write_text(tool.read_text().replace('exec install "$@"', 'install "$@"; echo extra >> "${@: -1}"; exit 0'))
    done = host("a")
    assert done.returncode == 1 and "differs" in done.stdout
    assert not (host.bot / "regent.allowed_signers").exists()


def test_the_real_ssh_keygen_gets_a_private_copy(desk, host):
    # It refuses a key file that others can read, and the entry may have been copied from another computer.
    entry(desk, "a")
    (desk.keys / "a").chmod(0o644)
    desk.keygen.write_text(desk.keygen.read_text().replace(
        "text = sys.stdin.read()", "text = sys.stdin.read()\nassert __import__('os').stat(key).st_mode & 0o77 == 0"))
    assert host("a").returncode == 0


def test_without_telegram_settings_nothing_is_asked(desk, host):
    entry(desk, "a")
    host.settings.write_text("TELEGRAM_CHAT_ID=77\n")
    done = host("a")
    assert done.returncode == 1 and "Telegram settings" in done.stdout and "blink" not in done.stderr


def test_an_old_merge_bot_is_left_alone(desk, host):
    entry(desk, "a")
    (host.bot / "regent.py").unlink()
    done = host("a")
    assert done.returncode == 1 and "update it first" in done.stdout and not list(host.bot.iterdir())


def test_the_installer_refuses_to_run_as_root(desk, host):
    entry(desk, "a")
    (host.bot.parent / "bin/id").write_text("#!/bin/sh\necho 0\n")
    done = host("a")
    assert done.returncode == 1 and "without sudo" in done.stdout and not host.log.exists()
