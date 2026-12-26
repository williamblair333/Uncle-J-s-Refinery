"""qfx3 step 3 (sudoers NOPASSWD -> PASSWD) against REAL sudo 1.9.15p5 + visudo in a throwaway container (12-19).

The run happens as user bill behind a real pty, so sudo's own password prompts are answered as William would answer
them. The pre-mortem HIGH: a wrong or unusable password after the edit would lock William out of sudo, so the one root
helper must restore the backup without any new sudo. Skips when docker or the image is missing.
"""
import shutil
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_x3"))
import sudoers_edit as se  # noqa: E402

IMAGE = "ghcr.io/catthehacker/ubuntu:act-24.04"
PW = "Right-pw-1"


# ---- classify(): pure -----------------------------------------------------------------------------------------------

def test_bills_lines_and_his_groups_are_rewritten_others_block():
    text = textwrap.dedent("""\
        Defaults env_reset
        # bill ALL=(ALL) NOPASSWD: ALL   (a comment is not a grant)
        root ALL=(ALL:ALL) ALL
        bill ALL=(ALL) NOPASSWD: ALL
        %adm ALL=(ALL) NOPASSWD:/usr/bin/true
        alice ALL=(ALL) NOPASSWD: ALL
        ALL ALL=(ALL) NOPASSWD: /bin/ls
        bill,alice ALL=(ALL) NOPASSWD: ALL
        @includedir /etc/sudoers.d
        """)
    new, mine, blocked = se.classify(text, "bill", {"adm"})
    assert mine == ["bill ALL=(ALL) NOPASSWD: ALL", "%adm ALL=(ALL) NOPASSWD:/usr/bin/true"]
    assert "bill ALL=(ALL) PASSWD: ALL" in new and "%adm ALL=(ALL) PASSWD:/usr/bin/true" in new
    assert [b.split(":")[0] for b in blocked] == ["not bill's"] * 3
    assert "# bill ALL=(ALL) NOPASSWD: ALL" in new


def test_uid_user_specs_are_grants_not_comments():
    """Review 12-19: sudo reads `#1000 ALL=...` as a user spec (uid 1000); it used to be skipped as a comment."""
    text = "#1000 ALL=(ALL) NOPASSWD: ALL\n#1001 ALL=(ALL) NOPASSWD: /bin/ls\n# a comment NOPASSWD: ALL\n"
    new, mine, blocked = se.classify(text, "bill", set(), uid=1000)
    assert mine == ["#1000 ALL=(ALL) NOPASSWD: ALL"] and "#1000 ALL=(ALL) PASSWD: ALL" in new
    assert blocked == ["not bill's: #1001 ALL=(ALL) NOPASSWD: /bin/ls"]
    assert "# a comment NOPASSWD: ALL" in new


@pytest.mark.parametrize("text, why", [
    ("bill ALL=(ALL) \\\n  NOPASSWD: ALL\n", "continued line"),
    ("#includedir /etc/other.d\n", "include outside"),
    ("@include /etc/sudoers.extra\n", "include outside"),
])
def test_what_a_person_must_read_blocks(text, why):
    _, mine, blocked = se.classify(text, "bill", set())
    assert not mine and blocked and blocked[0].startswith(why)


# ---- the real thing ---------------------------------------------------------------------------------------------------

def _have():
    return bool(shutil.which("docker")) and subprocess.run(
        ["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0


real = pytest.mark.skipif(not _have(), reason=f"needs docker and {IMAGE}")

DRIVE = r'''
import os, pty, select, sys, time
answers = sys.argv[1:]
pid, fd = pty.fork()
if pid == 0:
    os.execv("/usr/bin/python3", ["python3", "/opt/qfx3/sudoers_edit.py", "bill", "/var/backups/qfx3"])
seen, answered, deadline = b"", 0, time.monotonic() + 90
while time.monotonic() < deadline:
    if select.select([fd], [], [], 0.3)[0]:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        seen += chunk
        new = seen[answered:]  # a line break that arrives after an answer must not count as the same prompt again
        if b"password for bill" in new.lower() or new.rstrip().endswith(b"Password:"):
            answered = len(seen)
            answer = answers.pop(0) if answers else ""
            os.write(fd, b"\x03" if answer == "^C" else answer.encode() + b"\n")
_, status = os.waitpid(pid, 0)
sys.stdout.write(seen.decode(errors="replace"))
sys.exit(os.WEXITSTATUS(status))
'''


def test_the_driver_answers_each_prompt_once(tmp_path):
    """2026-12-25: a line break arriving late made it type the second password before sudo had asked."""
    child = tmp_path / "child.py"
    child.write_text(
        "import getpass, sys, time\n"
        "def ask(prompt):\n"
        "    got = getpass.getpass(prompt)\n"  # hides the typing and, like sudo, drops what was typed too early
        "    time.sleep(0.5)\n"
        "    return got\n"
        "sys.exit([ask('Password: '), ask('[sudo] password for bill: ')] != ['one', 'two'])\n")
    drive = DRIVE.replace('"/opt/qfx3/sudoers_edit.py", "bill", "/var/backups/qfx3"', repr(str(child)))
    assert drive != DRIVE
    r = subprocess.run([sys.executable, "-c", drive, "one", "two"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout


@pytest.fixture
def box():
    name = f"qfx3-sudo-{uuid.uuid4().hex[:12]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--entrypoint", "sleep", IMAGE, "600"],
                   check=True, capture_output=True)

    def root(cmd, check=True):
        return subprocess.run(["docker", "exec", name, "sh", "-c", cmd], capture_output=True, text=True, check=check)

    try:
        root(f"/usr/sbin/useradd -m -s /bin/bash bill && echo 'bill:{PW}' | /usr/sbin/chpasswd "
             "&& /usr/sbin/usermod -aG adm bill && mkdir -p /opt/qfx3 "
             "&& printf 'bill ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/90-bill && chmod 0440 /etc/sudoers.d/90-bill "
             "&& rm -f /etc/sudoers.d/runner /etc/sudoers.d/*nopass* 2>/dev/null; true")
        subprocess.run(["docker", "cp", str(ROOT / "scripts/qf_x3/sudoers_edit.py"), f"{name}:/opt/qfx3/"],
                       check=True, capture_output=True)
        root("cat > /opt/qfx3/drive.py <<'EOF'\n" + DRIVE + "\nEOF")
        # The image may ship other NOPASSWD grants (runner users): start from a set that is bill's alone.
        foreign = root("grep -rlE 'NOPASSWD' /etc/sudoers /etc/sudoers.d | grep -v 90-bill", check=False).stdout
        for path in foreign.split():
            root(f"sed -i 's/NOPASSWD://' {path}")
        assert root("visudo -c").returncode == 0

        def as_bill(*answers):
            return subprocess.run(["docker", "exec", "-u", "bill", name, "python3", "/opt/qfx3/drive.py", *answers],
                                  capture_output=True, text=True)

        def nopasswd_works():
            return subprocess.run(["docker", "exec", "-u", "bill", name, "sudo", "-n", "true"],
                                  capture_output=True).returncode == 0

        yield type("Box", (), {"name": name, "root": staticmethod(root), "as_bill": staticmethod(as_bill),
                               "nopasswd_works": staticmethod(nopasswd_works)})
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@real
def test_bill_ends_with_a_password_prompt_and_working_sudo(box):
    r = box.as_bill(PW, PW)
    assert r.returncode == 0, r.stdout
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) PASSWD: ALL\n"
    assert box.root("visudo -c").returncode == 0
    assert not box.nopasswd_works()
    ok = box.root(f"echo '{PW}' | su bill -c 'sudo -S -k true'", check=False)
    assert ok.returncode == 0, ok.stderr
    assert box.root("ls /var/backups/qfx3/*/etc__sudoers.d__90-bill").returncode == 0


@real
def test_wrong_password_after_the_edit_restores_inside_the_root_helper(box):
    # Preflight accepts the right password; after the install every answer is wrong (sudo allows 3 tries).
    r = box.as_bill(PW, "wrong", "wrong", "wrong")
    assert r.returncode == 4 and "backups restored: True" in r.stdout, r.stdout
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"
    assert box.root("visudo -c").returncode == 0
    assert box.nopasswd_works(), "the original NOPASSWD behaviour is back"


@real
def test_a_locked_password_refuses_before_any_change(box):
    box.root("/usr/bin/passwd -l bill")
    r = box.as_bill(PW, PW)
    assert r.returncode == 3 and "no usable local password" in r.stdout, r.stdout
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"


@real
def test_a_wrong_password_in_preflight_changes_nothing(box):
    r = box.as_bill("wrong", "wrong", "wrong")
    assert r.returncode == 3 and "did not work; nothing changed" in r.stdout, r.stdout
    assert box.nopasswd_works()


@real
def test_a_foreign_nopasswd_line_refuses_and_stays(box):
    box.root("printf 'nobody ALL=(ALL) NOPASSWD: /bin/true\\n' > /etc/sudoers.d/50-other && chmod 0440 "
             "/etc/sudoers.d/50-other")
    r = box.as_bill(PW, PW)
    assert r.returncode == 3 and "not bill's: nobody" in r.stdout, r.stdout
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"
    assert box.root("cat /etc/sudoers.d/50-other").stdout == "nobody ALL=(ALL) NOPASSWD: /bin/true\n"


@real
def test_ctrl_c_at_the_post_edit_prompt_restores(box):
    """Review 12-19: an interrupt after the install used to leave the edit in place with no journal entry. The root
    helper ignores SIGINT and restores on any exit without commit."""
    r = box.as_bill(PW, "^C")
    assert "KeyboardInterrupt" in r.stdout, r.stdout   # killed by SIGINT, so the pty driver sees status 0
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and box.root("cat /etc/sudoers.d/90-bill").stdout != \
            "bill ALL=(ALL) NOPASSWD: ALL\n":
        time.sleep(0.5)
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n", r.stdout
    assert box.root("visudo -c").returncode == 0
    assert box.nopasswd_works()


@real
@pytest.mark.parametrize("setup, run_dir", [
    # root-owned, but not under the backup dir
    ("mkdir -p /tmp/forge && printf 'bill ALL=(ALL) NOPASSWD: /bin/forged\\n' > /tmp/forge/etc__sudoers.d__90-bill",
     "/tmp/forge"),
    # under the backup dir, but the backup targets a file that is not sudoers
    ("mkdir -p -m 700 /var/backups/qfx3/X && printf 'x\\n' > /var/backups/qfx3/X/etc__passwd", "/var/backups/qfx3/X"),
    # under the backup dir, but bill owns it (an agent session could have written it)
    ("mkdir -p -m 700 /var/backups/qfx3/Y && printf 'bill ALL=(ALL) NOPASSWD: /bin/forged\\n' > "
     "/var/backups/qfx3/Y/etc__sudoers.d__90-bill && chown -R bill /var/backups/qfx3/Y", "/var/backups/qfx3/Y"),
])
def test_undo_refuses_a_forged_journal_path(box, setup, run_dir):
    box.root(setup)
    before = box.root("cat /etc/passwd").stdout
    out = box.root(f"cd /opt/qfx3 && python3 -c 'import sudoers_edit as s; print(s.undo(\"{run_dir}\", sudo=()))'")
    assert out.stdout.strip() == "False", out.stderr
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"
    assert box.root("cat /etc/passwd").stdout == before


@real
def test_a_caller_that_dies_before_commit_gets_the_files_restored(box):
    """The helper restores on stdin EOF without a commit: a SIGKILLed qfx3 or a closed terminal after the install."""
    code = ("import base64, os, sys; sys.path.insert(0, '/opt/qfx3'); import sudoers_edit as s\n"
            "h = s.Helper('/var/backups/qfx3')\n"
            "r = h.ask('install', path='/etc/sudoers.d/90-bill', "
            "data=base64.b64encode(b'bill ALL=(ALL) PASSWD: ALL\\n').decode())\n"
            "print('installed', r['ok'], flush=True)\nos._exit(0)\n")
    out = subprocess.run(["docker", "exec", "-u", "bill", box.name, "python3", "-c", code], capture_output=True,
                         text=True)
    assert "installed True" in out.stdout, out.stdout + out.stderr
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and box.root("cat /etc/sudoers.d/90-bill").stdout != \
            "bill ALL=(ALL) NOPASSWD: ALL\n":
        time.sleep(0.5)
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"
    assert box.root("visudo -c").returncode == 0


@real
def test_a_fake_su_earlier_on_path_is_never_run(box):
    """Review 12-19: Debian puts ~/.local/bin first; a fake `su` there would capture the password and exit 0."""
    box.root("mkdir -p /home/bill/.local/bin && printf '#!/bin/sh\\ntouch /tmp/fake-su-ran\\nexit 0\\n' > "
             "/home/bill/.local/bin/su && printf '#!/bin/sh\\ntouch /tmp/fake-sudo-ran\\nexit 0\\n' > "
             "/home/bill/.local/bin/sudo && chmod 755 /home/bill/.local/bin/su /home/bill/.local/bin/sudo "
             "&& chown -R bill /home/bill/.local")
    code = ("import sys; sys.path.insert(0, '/opt/qfx3'); import sudoers_edit as s; "
            "print(s.password_accepted('bill'), s.nopasswd_still_works())")
    out = subprocess.run(["docker", "exec", "-u", "bill", "-e", "PATH=/home/bill/.local/bin:/usr/bin:/bin", box.name,
                          "python3", "-c", code], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert box.root("test -e /tmp/fake-su-ran", check=False).returncode != 0, out.stdout + out.stderr
    assert box.root("test -e /tmp/fake-sudo-ran", check=False).returncode != 0, out.stdout + out.stderr
    assert out.stdout.split()[0] == "False", "no tty, no password: the real su refuses"


@real
def test_undo_puts_nothing_back_when_the_set_would_not_parse(box):
    """Review 12-19: undo used to overwrite file by file and only then run visudo -c. A backup that is broken, or that
    clashes with a current drop-in, must leave every file as it is."""
    before = box.root("cat /etc/sudoers.d/90-bill").stdout
    # Broken alone.
    box.root("mkdir -p -m 700 /var/backups/qfx3/B && printf 'bill ALL=(ALL) BROKEN NOPASSWD\\n' > "
             "/var/backups/qfx3/B/etc__sudoers.d__90-bill")
    undo = "cd /opt/qfx3 && python3 -c 'import sudoers_edit as s; print(s.undo(\"/var/backups/qfx3/{}\", sudo=()))'"
    assert box.root(undo.format("B")).stdout.strip() == "False"
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == before
    # Parses alone, clashes with a current drop-in (the same alias defined twice).
    box.root("printf 'Cmnd_Alias QFX3X = /bin/false\\n' > /etc/sudoers.d/50-alias && chmod 0440 /etc/sudoers.d/50-alias")
    assert box.root("visudo -c").returncode == 0
    box.root("mkdir -p -m 700 /var/backups/qfx3/C && printf 'Cmnd_Alias QFX3X = /bin/true\\nbill ALL=(ALL) NOPASSWD: "
             "QFX3X\\n' > /var/backups/qfx3/C/etc__sudoers.d__90-bill")
    assert box.root("visudo -cf /var/backups/qfx3/C/etc__sudoers.d__90-bill").returncode == 0, "parses alone"
    assert box.root(undo.format("C")).stdout.strip() == "False"
    assert box.root("cat /etc/sudoers.d/90-bill").stdout == before
    assert box.root("visudo -c").returncode == 0


def _left(box):
    code = "import sys; sys.path.insert(0, '/opt/qfx3'); import sudoers_edit as s; print(repr(s.nopasswd_left()))"
    out = subprocess.run(["docker", "exec", "-u", "bill", box.name, "python3", "-c", code], capture_output=True,
                         text=True)
    return eval(out.stdout.strip()), out


@real
def test_check_sees_every_nopasswd_grant_on_real_sudo(box):
    """qfx3 check: `sudo -n true` misses a per-command grant; `sudo -n -l` (listpw=any) catches it."""
    left, out = _left(box)
    assert left and "works without a password" in left[0], out
    box.root("printf 'bill ALL=(ALL) PASSWD: ALL\\nbill ALL=(root) NOPASSWD: /usr/bin/id\\n' > /etc/sudoers.d/90-bill")
    left, out = _left(box)
    assert left and any("NOPASSWD: /usr/bin/id" in line for line in left), out
    box.root("printf 'bill ALL=(ALL) PASSWD: ALL\\n' > /etc/sudoers.d/90-bill")
    left, out = _left(box)
    assert left == [], out


@real
def test_a_group_grant_is_rewritten_and_undo_puts_it_back(box):
    box.root("printf '%%adm ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/80-adm && chmod 0440 /etc/sudoers.d/80-adm")
    r = box.as_bill(PW, PW)
    assert r.returncode == 0, r.stdout
    assert box.root("cat /etc/sudoers.d/80-adm").stdout == "%adm ALL=(ALL) PASSWD: ALL\n"
    run_dir = box.root("ls -d /var/backups/qfx3/2*").stdout.split()[-1]
    undo = box.root(f"cd /opt/qfx3 && python3 -c 'import sudoers_edit as s; print(s.undo(\"{run_dir}\", sudo=()))'")
    assert undo.stdout.strip() == "True", undo.stderr
    assert box.root("cat /etc/sudoers.d/80-adm").stdout == "%adm ALL=(ALL) NOPASSWD: ALL\n"
    assert box.nopasswd_works()
