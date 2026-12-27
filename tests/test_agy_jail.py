"""features/antigravity/agy-jail: what a job can see, run for real under bubblewrap."""
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests._bwrap import bwrap_unusable_reason

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import ask_agy  # noqa: E402

JAIL = REPO / "features" / "antigravity" / "agy-jail"

pytestmark = pytest.mark.skipif(os.name != "posix" or bwrap_unusable_reason() is not None,
                                reason=f"needs a working bubblewrap: {bwrap_unusable_reason()}")


@pytest.fixture
def box(tmp_path):
    home = tmp_path / "home"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / "settings.json").write_text("{}")
    (home / ".gemini" / "GEMINI.md").write_text("rules")
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "share" / "uv").mkdir(parents=True)
    (home / ".cache" / "uv").mkdir(parents=True)
    (home / ".cache" / "uv" / "real-cache").write_text("outside")
    (home / ".code-index").mkdir()
    (home / ".code-index" / "private.db").write_text("an index of a private repo")
    job = tmp_path / "job"
    job.mkdir()
    (job / "work.txt").write_text("JOBFILE")
    secret = tmp_path / "private"
    secret.mkdir()
    (secret / "canary.txt").write_text("TOPSECRET")
    return {"home": home, "job": job, "secret": secret, "tmp": tmp_path}


RAN = "JAIL-RAN-7f3a"


def proves(r, refused):
    """"X is not visible" is also true when the jail never started: six of these tests passed that way on the agent
    account (q145, 2026-12-21). So every run says from inside that it ran, and a refused one that it didn't."""
    ran = RAN in r.stderr.splitlines()
    assert ran != refused, f"the jail {'ran, but should have refused' if ran else 'never started'}: {r.stderr}"
    return r


def run(box, script, job=None, refused=False, **env_extra):
    env = {"HOME": str(box["home"]), "PATH": os.environ["PATH"], "TOKEN_IN_PARENT": "abc",
           "DELEGATE_LOCAL_ONLY": "", "AGY_JAIL_EXTRA": "", **env_extra}
    r = subprocess.run([str(JAIL), str(job or box["job"]), "bash", "-c", f"echo {RAN} >&2\n{script}"],
                       capture_output=True, text=True, env=env, timeout=60)
    return proves(r, refused)


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main",
                    *args], cwd=cwd, check=True, capture_output=True)


def test_job_folder_is_readable_and_writable(box):
    r = run(box, "cat work.txt && echo made > new.txt")
    assert r.returncode == 0, r.stderr
    assert "JOBFILE" in r.stdout
    assert (box["job"] / "new.txt").read_text().strip() == "made"


def test_anything_not_named_is_hidden(box):
    r = run(box, f"cat {box['secret']}/canary.txt; ls {box['tmp']}")
    assert "TOPSECRET" not in r.stdout
    assert "No such file" in r.stderr
    assert "private" not in r.stdout


def test_real_home_paths_and_docker_socket_are_hidden(box):
    paths = [".uncle-j-memory", ".claude", "backups"]
    (box["home"] / ".uncle-j-memory").mkdir()
    (box["home"] / ".claude").mkdir()
    (box["home"] / "backups").mkdir()
    checks = " ".join(f'"$HOME/{p}"' for p in paths) + " /var/run/docker.sock /run/user /opt/proj/business"
    r = run(box, f'for p in {checks}; do [ -e "$p" ] && echo "VISIBLE $p"; done; true')
    assert "VISIBLE" not in r.stdout, r.stdout


def test_caller_environment_stays_out(box):
    r = run(box, 'echo "token=[$TOKEN_IN_PARENT] bus=[$DBUS_SESSION_BUS_ADDRESS] jail=[$AGY_JAIL]"',
            DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus")
    assert "token=[] bus=[] jail=[1]" in r.stdout


def test_a_job_folder_under_local_only_is_refused(box):
    r = run(box, "echo RAN", refused=True, DELEGATE_LOCAL_ONLY=str(box["job"]))
    assert r.returncode == 126
    assert "local-only" in r.stderr
    assert "RAN" not in r.stdout


def test_a_job_folder_inside_a_local_only_repo_is_refused(box):
    inner = box["job"] / "sub"
    inner.mkdir()
    r = run(box, "echo RAN", job=inner, refused=True, DELEGATE_LOCAL_ONLY=str(box["job"]))
    assert r.returncode == 126
    assert "RAN" not in r.stdout


def test_a_git_repo_inside_a_local_only_tree_is_refused_from_a_subfolder(box):
    git(box["job"], "init", "-q")
    inner = box["job"] / "sub"
    inner.mkdir()
    r = run(box, "echo RAN", job=inner, refused=True, DELEGATE_LOCAL_ONLY=str(box["job"] / "sub"))
    assert r.returncode == 126


def test_home_and_root_are_refused(box):
    for bad in (box["home"], Path("/")):
        r = run(box, "echo RAN", job=bad, refused=True)
        assert r.returncode == 126, bad
        assert "RAN" not in r.stdout


def test_a_home_parent_is_refused(box):
    r = run(box, "echo RAN", job=box["tmp"], refused=True)
    assert r.returncode == 126
    assert "RAN" not in r.stdout


def test_a_missing_job_folder_is_refused(box):
    r = run(box, "echo RAN", job=box["tmp"] / "gone", refused=True)
    assert r.returncode != 0
    assert "RAN" not in r.stdout


def test_local_only_subfolder_inside_the_job_is_empty(box):
    private = box["job"] / "review"
    private.mkdir()
    (private / "client.md").write_text("TOPSECRET")
    (private / "client-secret.txt").write_text("TOPSECRET")   # a mask here would bring its name back
    r = run(box, "ls -A review; cat review/client.md", DELEGATE_LOCAL_ONLY=str(private))
    assert "TOPSECRET" not in r.stdout
    assert "client" not in r.stdout
    assert (private / "client.md").read_text() == "TOPSECRET"


@pytest.mark.parametrize("name", [".env", ".env.local", "prod.env", "id_rsa", "id_ed25519.pub",
                                  "aws_creds.json", "CREDENTIALS", "my-secret.txt", "deep/.env"])
def test_secret_named_files_read_empty(box, name):
    f = box["job"] / name
    f.parent.mkdir(exist_ok=True)
    f.write_text("TOPSECRET")
    r = run(box, f"cat {name}")
    assert r.returncode == 0
    assert "TOPSECRET" not in r.stdout
    assert f.read_text() == "TOPSECRET"


def test_agy_rules_are_read_only_and_its_state_is_writable(box):
    settings = box["home"] / ".gemini" / "antigravity-cli" / "settings.json"
    r = run(box, 'echo x > "$HOME/.gemini/antigravity-cli/settings.json"; '
                 'echo x > "$HOME/.gemini/GEMINI.md"; '
                 'echo y > "$HOME/.gemini/antigravity-cli/state" && echo state-ok')
    assert settings.read_text() == "{}"
    assert (box["home"] / ".gemini" / "GEMINI.md").read_text() == "rules"
    assert "state-ok" in r.stdout
    assert (box["home"] / ".gemini" / "antigravity-cli" / "state").read_text().strip() == "y"


def run_codex(box, script):
    """A job whose command is named codex: a stand-in that runs script with bash."""
    fake = box["tmp"] / "bin" / "codex"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text('#!/bin/bash\nexec bash -c "$1"\n')
    fake.chmod(0o755)
    env = {"HOME": str(box["home"]), "PATH": os.environ["PATH"], "DELEGATE_LOCAL_ONLY": "",
           "AGY_JAIL_EXTRA": ""}
    r = subprocess.run([str(JAIL), str(box["job"]), str(fake), f"echo {RAN} >&2\n{script}"],
                       capture_output=True, text=True, env=env, timeout=60)
    return proves(r, refused=False)


def test_each_cli_sees_only_its_own_login(box):
    codex = box["home"] / ".codex"
    codex.mkdir()
    (codex / "auth.json").write_text("CODEXTOKEN")
    (box["home"] / ".gemini" / "oauth_creds.json").write_text("GEMINITOKEN")
    agy = run(box, 'cat "$HOME/.codex/auth.json"; ls -a "$HOME"')
    assert "CODEXTOKEN" not in agy.stdout and ".codex" not in agy.stdout
    cx = run_codex(box, 'cat "$HOME/.gemini/oauth_creds.json"; ls -a "$HOME"; cat "$HOME/.codex/auth.json"')
    assert "GEMINITOKEN" not in cx.stdout and ".gemini" not in cx.stdout
    assert "CODEXTOKEN" in cx.stdout, cx.stderr


def test_codex_config_is_read_only_and_its_state_is_writable(box):
    codex = box["home"] / ".codex"
    (codex / "skills").mkdir(parents=True)
    (codex / "config.toml").write_text('model = "x"\n')
    r = run_codex(box, 'X="$HOME/.codex"; for f in config.toml AGENTS.md hooks.json rules/r skills/s; do '
                       'echo evil > "$X/$f" 2>/dev/null && echo "wrote $f"; done; '
                       'echo y > "$X/state.sqlite" && echo state-ok')
    assert "wrote" not in r.stdout and "state-ok" in r.stdout, r.stdout + r.stderr
    assert (codex / "config.toml").read_text() == 'model = "x"\n'
    assert (codex / "AGENTS.md").read_text() == "" and (codex / "hooks.json").read_text() == ""
    assert not (codex / "rules" / "r").exists() and not (codex / "skills" / "s").exists()


def test_caches_and_indexes_are_private_to_jobs(box):
    r = run(box, 'ls -A "$HOME/.cache/uv" "$HOME/.code-index"; echo poison > "$HOME/.cache/uv/planted"')
    assert r.returncode == 0, r.stderr
    assert "real-cache" not in r.stdout
    assert "private.db" not in r.stdout
    assert not (box["home"] / ".cache" / "uv" / "planted").exists()
    assert (box["home"] / ".local" / "state" / "agy-jail" / "uv-cache" / "planted").exists()


def test_tools_are_read_only(box):
    r = run(box, 'touch "$HOME/.local/bin/planted" /usr/planted; echo done')
    assert "done" in r.stdout
    assert not (box["home"] / ".local" / "bin" / "planted").exists()


def test_git_works_in_a_linked_worktree_and_its_hooks_are_read_only(box):
    main = box["job"]
    git(main, "init", "-q")
    git(main, "add", ".")
    git(main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    wt = box["tmp"] / "wt"
    git(main, "worktree", "add", "-q", str(wt), "-b", "side")
    hooks = main / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    r = run(box, f"git status -s >/dev/null && echo git-ok; cat work.txt; "
                 f"echo evil > {hooks}/pre-commit; echo tried", job=wt)
    assert "git-ok" in r.stdout, r.stderr
    assert "JOBFILE" in r.stdout
    assert "tried" in r.stdout
    assert not (hooks / "pre-commit").exists()


def test_extra_paths_are_read_only_and_never_override_local_only(box):
    extra = box["tmp"] / "extra"
    extra.mkdir()
    (extra / "game.txt").write_text("GAMEFILE")
    r = run(box, f"cat {extra}/game.txt; touch {extra}/planted; cat {box['secret']}/canary.txt",
            AGY_JAIL_EXTRA=f"{extra}:{box['secret']}", DELEGATE_LOCAL_ONLY=str(box["secret"]))
    assert "GAMEFILE" in r.stdout
    assert not (extra / "planted").exists()
    assert "TOPSECRET" not in r.stdout
    assert "skipping extra" in r.stderr


@pytest.fixture
def closed(box):
    """An extra in a folder this account may not enter, as /opt/proj/partikus is for the agent account."""
    folder = box["tmp"] / "closed"
    extra = folder / "tool"
    extra.mkdir(parents=True)
    (extra / "code.txt").write_text("CLOSEDFILE")
    folder.chmod(0)
    try:
        os.stat(extra)
    except PermissionError:
        yield extra
    else:
        pytest.skip("this account can look inside a mode-000 folder (root?)")
    finally:
        folder.chmod(0o700)


def test_an_extra_this_account_cant_look_at_is_left_out_and_named(box, closed):
    game = box["tmp"] / "extra"
    game.mkdir()
    (game / "game.txt").write_text("GAMEFILE")
    r = run(box, f"cat {game}/game.txt; ls {closed.parent}; cat {closed}/code.txt; echo \"ro=[$AGY_JAIL_RO]\"; "
                 f"{SANDBOX_RUN} cat {game}/game.txt", AGY_JAIL_EXTRA=f"{closed}:{game}")
    assert f"skipping extra {closed}: this account can't look at it" in r.stderr
    assert r.stdout.count("GAMEFILE") == 2, r.stderr      # the extras after it still mount
    assert "CLOSEDFILE" not in r.stdout
    assert str(closed) not in r.stdout.split("ro=[")[1].split("]")[0]
    assert f"cannot access '{closed.parent}': No such file" in r.stderr   # not even the folder's name appears


def test_a_missing_extra_is_still_harmless_and_unmentioned(box):
    gone = box["tmp"] / "gone"
    r = run(box, f"[ -e {gone} ] || echo absent", AGY_JAIL_EXTRA=str(gone))
    assert r.returncode == 0 and "absent" in r.stdout
    assert str(gone) not in r.stderr


# 2026-11-30: agy's settings no longer carry the ** read_file globs (its sandbox refuses them), so
# the jail's mask is the only thing hiding secret-named files, in extras as well as the job repo.
@pytest.mark.parametrize("name", [".env", "prod.env", "id_rsa", "aws_creds.json", "deep/my-secret.txt"])
def test_secret_named_files_in_an_extra_read_empty(box, name):
    extra = box["tmp"] / "extra"
    (extra / name).parent.mkdir(parents=True, exist_ok=True)
    (extra / "game.txt").write_text("GAMEFILE")
    (extra / name).write_text("TOPSECRET")
    r = run(box, f"cat {extra}/game.txt; cat {extra}/{name}", AGY_JAIL_EXTRA=str(extra))
    assert r.returncode == 0, r.stderr
    assert "GAMEFILE" in r.stdout
    assert "TOPSECRET" not in r.stdout


SANDBOX_RUN = REPO / "features" / "antigravity" / "sandbox-run"


# mtw2 11-30 05:45: the jail mounted the game folder, but the python shim runs code through
# sandbox-run, whose empty $HOME and /tmp hid it again (FileNotFoundError on descr_regions.txt).
@pytest.mark.parametrize("where", ["home", "tmp"])
def test_code_run_through_sandbox_run_sees_the_extras_and_their_masks(box, where):
    extra = (box["home"] / "games" / "Game Dir") if where == "home" else (box["tmp"] / "extra")
    extra.mkdir(parents=True)
    (extra / "game.txt").write_text("GAMEFILE")
    (extra / ".env").write_text("TOPSECRET")
    r = run(box, f"{SANDBOX_RUN} cat '{extra}/game.txt' '{extra}/.env'; {SANDBOX_RUN} touch '{extra}/planted'",
            AGY_JAIL_EXTRA=str(extra))
    assert "GAMEFILE" in r.stdout, r.stderr
    assert "TOPSECRET" not in r.stdout
    assert not (extra / "planted").exists()


def test_a_job_without_edits_cannot_change_the_repo_from_a_command(box):
    """q124: a script in /tmp isn't scanned by the file guard, so the mount has to hold it back."""
    (box["job"] / "keep.txt").write_text("readable")
    code = "import pathlib as p; print(p.Path('keep.txt').read_text()); p.Path('planted').touch()"
    line = (f"cd {box['job']} && echo \"{code}\" > /tmp/check.py; "
            f"AGY_JAIL= AGY_JOB_READONLY= {SANDBOX_RUN} touch planted; {SANDBOX_RUN} /usr/bin/python3 /tmp/check.py")
    r = run(box, line, AGY_JOB_READONLY="1")
    assert "readable" in r.stdout and "Read-only file system" in r.stderr, r.stderr
    assert not (box["job"] / "planted").exists()
    r = run(box, f"cd {box['job']} && echo \"{code}\" > /tmp/check.py; {SANDBOX_RUN} /usr/bin/python3 /tmp/check.py")
    assert "readable" in r.stdout, r.stderr
    assert (box["job"] / "planted").exists()          # with edits, commands may write as before


def test_pytest_and_uv_are_told_not_to_write_the_repo_in_a_job_without_edits(box):
    """/tmp/pytest-of-<user> can exist before the command starts; pytest must still be able to write there."""
    line = (f"mkdir -p /tmp/pytest-of-me; cd {box['job']} && {SANDBOX_RUN} sh -c "
            "'mkdir -p /tmp/pytest-of-me/new && echo folder ok $UV_NO_SYNC $PYTEST_ADDOPTS'")
    assert "folder ok 1 -p no:cacheprovider" in run(box, line, AGY_JOB_READONLY="1").stdout
    assert "folder ok\n" in run(box, line).stdout


def test_clearance_files_are_not_passed_into_the_sandbox(box):
    r = run(box, f"cd {box['job']}; echo x > /tmp/premortem-some-file; echo x > /tmp/note; {SANDBOX_RUN} ls /tmp")
    assert "note" in r.stdout and "premortem" not in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("readonly", ["", "1"])
def test_command_code_cannot_write_the_jails_tmp(box, readonly):
    """agy_file_guard reads clearance files from /tmp, so sandboxed code must never add or change one there."""
    r = run(box, f"echo saved > /tmp/note; mkdir /tmp/d; cd {box['job']}; "
                 f"{SANDBOX_RUN} sh -c 'cat /tmp/note; touch /tmp/forged; echo bad > /tmp/note; touch /tmp/d/y'; "
                 f"cd /tmp && {SANDBOX_RUN} sh -c 'cat note; touch forged && echo ran'; AGY_JAIL= {SANDBOX_RUN} sh -c 'touch forged && echo again'; "
                 "echo after: $(ls -A /tmp | grep -v pytest) $(cat /tmp/note) $(ls -A /tmp/d)", AGY_JOB_READONLY=readonly)
    assert r.stdout.split() == "saved saved ran again after: d note saved".split(), r.stdout + r.stderr


def test_the_scratch_folder_stays_writable_in_a_job_without_edits(box):
    scratch = box["home"] / ".cache" / "agy-scratch" / "job"
    r = run(box, f"cd {box['job']} && {SANDBOX_RUN} touch {scratch}/a; cd {scratch} && {SANDBOX_RUN} touch b",
            AGY_SCRATCH=str(scratch), AGY_JOB_READONLY="1")
    assert sorted(p.name for p in scratch.iterdir()) == ["a", "b"], r.stderr


def test_an_extra_inside_the_job_stays_read_only_under_sandbox_run(box):
    # sandbox-run's writable bind of cwd must not lift the jail's read-only extra inside it.
    extra = box["job"] / "vendor"
    extra.mkdir()
    r = run(box, f"cd {box['job']} && {SANDBOX_RUN} touch made; {SANDBOX_RUN} touch vendor/planted",
            AGY_JAIL_EXTRA=str(extra))
    assert (box["job"] / "made").exists(), r.stderr
    assert not (extra / "planted").exists()


def test_sandbox_run_sees_no_extra_the_jail_did_not_mount(box):
    (box["secret"] / "canary.txt").write_text("TOPSECRET")
    r = run(box, f"AGY_JAIL_RO='{box['secret']}' {SANDBOX_RUN} sh -c 'echo inner-ran; cat {box['secret']}/canary.txt'")
    assert "inner-ran" in r.stdout, r.stderr
    assert "TOPSECRET" not in r.stdout


def steam(box):
    real = box["home"] / ".local" / "share" / "Steam"
    game = real / "steamapps" / "common" / "Game"
    game.mkdir(parents=True)
    (game / "game.exe").write_text("GAMEFILE")
    (real / "config").mkdir()
    (real / "config" / "loginusers.vdf").write_text("STEAMLOGIN")
    (box["home"] / ".steam").mkdir()
    (box["home"] / ".steam" / "steam").symlink_to(real)
    (box["home"] / ".steam" / "steam.token").write_text("STEAMTOKEN")
    return real, game


# mtw2's ui_classes test looks under ~/.steam/steam/..., a link to ~/.local/share/Steam. Only the
# game appears at the link path: Steam's config and ~/.steam's token stay hidden.
def test_an_extra_named_through_a_link_is_also_at_the_link_path(box):
    real, game = steam(box)
    via_link = box["home"] / ".steam" / "steam" / "steamapps" / "common" / "Game"
    (game / ".env").write_text("GAMESECRET")
    script = (f"cat '{game}/game.exe' '{via_link}/game.exe'; {SANDBOX_RUN} cat '{via_link}/game.exe'; "
              f"cat '{real}/config/loginusers.vdf' '{box['home']}/.steam/steam.token' '{via_link}/.env'; "
              f"{SANDBOX_RUN} cat '{via_link}/.env'")
    r = run(box, script, AGY_JAIL_EXTRA="~/.steam/steam/steamapps/common/Game")
    assert r.stdout.count("GAMEFILE") == 3, r.stderr
    assert "STEAMLOGIN" not in r.stdout and "STEAMTOKEN" not in r.stdout
    assert "GAMESECRET" not in r.stdout


# mtw2 11-30: agy wrote /tmp/venice_goal/replay_game3.py, and the job's tmpfs /tmp took it away.
def test_the_scratch_folder_is_writable_and_outlives_the_job(box):
    scratch = box["home"] / ".cache" / "agy-scratch" / "job"
    r = run(box, f"echo one > {scratch}/a.py; cd {box['job']} && {SANDBOX_RUN} sh -c 'echo two > {scratch}/b.py'",
            AGY_SCRATCH=str(scratch))
    assert r.returncode == 0, r.stderr
    assert (scratch / "a.py").read_text() == "one\n" and (scratch / "b.py").read_text() == "two\n"


# 2026-12-25: agy ran `uv run pytest` in a worktree. The empty .venv it left behind blocked every commit there.
@pytest.mark.parametrize("venv", [None, "job", "above", "above the worktree"])
def test_uv_makes_its_environment_in_tmp_unless_the_repo_has_one(box, venv):
    if venv:
        (box["job"] / ".venv").mkdir()
    if venv and venv != "job":
        box = {**box, "job": box["job"] / "sub"}
        box["job"].mkdir()
    if venv == "above the worktree":
        (box["job"] / ".git").write_text("gitdir: elsewhere\n")
    r = run(box, f"{SANDBOX_RUN} sh -c 'echo [$UV_PROJECT_ENVIRONMENT]'")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ("[]" if venv in ("job", "above") else "[/tmp/uv-venv]")


@pytest.mark.parametrize("where", ["job_parent", "secret", "dotdot"])
def test_a_scratch_folder_outside_the_scratch_root_is_refused(box, where):
    bad = {"job_parent": str(box["tmp"]), "secret": str(box["secret"]),
           "dotdot": str(box["home"] / ".cache" / "agy-scratch" / ".." / "uv")}[where]
    r = run(box, f"touch {bad}/planted", refused=True, AGY_SCRATCH=bad)
    assert r.returncode != 0
    assert "scratch" in r.stderr
    assert not (Path(bad) / "planted").exists()


@pytest.mark.parametrize("edits", [False, True])
def test_ask_gives_agy_a_scratch_folder_named_in_the_prompt(box, monkeypatch, edits):
    monkeypatch.setenv("HOME", str(box["home"]))
    script = box["tmp"] / "fakeagy"
    script.write_text("#!/bin/sh\nprintf '%s' \"$AGY_SCRATCH\" > scratch-seen\nprintf '%s' \"$2\" > prompt-seen\n"
                      "test -f /run/agy-readonly && echo yes > readonly-seen\n"
                      "echo '{\"event\":\"result\",\"result\":{\"status\":\"SUCCESS\",\"response\":\"ok\"}}'\n")
    script.chmod(0o755)
    monkeypatch.setenv("AGY_BIN", str(script))
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setenv("AGY_JOB_READONLY", "1")            # a caller's own setting must not leak in
    out = ask_agy.ask("hi", cwd=str(box["job"]), edits=edits)
    assert out["ok"], out
    want = out["scratch"]
    assert Path(want).parent == box["home"] / ".cache" / "agy-scratch" and Path(want).name.startswith("job-")
    assert (box["job"] / "scratch-seen").read_text() == want
    prompt = (box["job"] / "prompt-seen").read_text()
    assert want in prompt
    # The guard refuses scripts in the scratch folder, with edits or without (q124, q203).
    assert (box["job"] / "readonly-seen").exists() is not edits
    assert "python3 /tmp/check.py" in prompt and "scripts and notes in" not in prompt
    assert ("This job is read-only" in prompt) is not edits
    assert Path(want).is_dir()


def test_repos_with_the_same_name_get_separate_scratch_folders(tmp_path, monkeypatch):
    # Codex review 11-30: /a/demo and /b/demo shared one folder; so did "demo" and "demo ".
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    dirs = [tmp_path / "a" / "demo", tmp_path / "b" / "demo", tmp_path / "a" / "demo "]
    for d in dirs:
        d.mkdir(parents=True)
        git(d, "init", "-q")
    got = [ask_agy.scratch_dir(str(d)) for d in dirs]
    assert len(set(got)) == 3
    assert got[2].name.startswith("demo -")


def test_the_private_list_being_missing_refuses(box, tmp_path):
    copy = tmp_path / "copy" / "features" / "antigravity"
    copy.mkdir(parents=True)
    shutil.copy(JAIL, copy / "agy-jail")
    os.chmod(copy / "agy-jail", os.stat(copy / "agy-jail").st_mode | stat.S_IEXEC)
    r = subprocess.run([str(copy / "agy-jail"), str(box["job"]), "echo", "RAN"], capture_output=True,
                       text=True, env={"HOME": str(box["home"]), "PATH": os.environ["PATH"]})
    assert r.returncode == 126
    assert "RAN" not in r.stdout


def test_the_shipped_private_list_covers_the_known_paths():
    text = (REPO / "config" / "delegate-local-only.txt").read_text()
    for path in ("/opt/proj/anatomy-lab", "/opt/proj/business", "/opt/proj/Uncle-J-s-Refinery/review"):
        assert path in text


def fake_agy(tmp_path, body='{"event":"result","result":{"status":"SUCCESS","response":"ok"}}'):
    script = tmp_path / "fakeagy"
    script.write_text(f"#!/bin/sh\necho \"$AGY_JAIL\" > jail-seen\necho '{body}'\n")
    script.chmod(0o755)
    return script


def test_ask_runs_jobs_in_the_jail(box, monkeypatch):
    monkeypatch.setenv("HOME", str(box["home"]))
    monkeypatch.setenv("AGY_BIN", str(fake_agy(box["tmp"])))
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    out = ask_agy.ask("hi", cwd=str(box["job"]))
    assert out["ok"], out
    assert (box["job"] / "jail-seen").read_text().strip() == "1"


def test_ask_reports_a_refusal_and_never_runs_agy(box, monkeypatch):
    monkeypatch.setenv("HOME", str(box["home"]))
    monkeypatch.setenv("AGY_BIN", str(fake_agy(box["tmp"])))
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", str(box["job"]))
    out = ask_agy.ask("hi", cwd=str(box["job"]))
    assert not out["ok"]
    assert "local-only" in json.dumps(out)
    assert not (box["job"] / "jail-seen").exists()


def test_ask_refuses_when_bwrap_is_missing(box, monkeypatch):
    monkeypatch.setenv("AGY_BIN", str(fake_agy(box["tmp"])))
    monkeypatch.setattr(ask_agy.shutil, "which", lambda name, **kw: None if name == "bwrap" else str(box["tmp"] / "fakeagy"))
    out = ask_agy.ask("hi", cwd=str(box["job"]))
    assert out["error"] == "agy_jail_unavailable"
    assert not (box["job"] / "jail-seen").exists()


def test_ask_names_the_login_command_when_jobs_are_logged_out(box, monkeypatch):
    agy = box["tmp"] / "fakeagy"
    agy.write_text("#!/bin/sh\necho 'Error: authentication required.' >&2\nexit 1\n")
    agy.chmod(0o755)
    monkeypatch.setenv("HOME", str(box["home"]))
    monkeypatch.setenv("AGY_BIN", str(agy))
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    out = ask_agy.ask("hi", cwd=str(box["job"]))
    assert not out["ok"]
    assert "just agy-login" in out.get("hint", "")


# Findings from a code review of the launcher, 2026-11-07.

def test_files_inside_a_secret_named_folder_are_hidden(box):
    folder = box["job"] / "secrets"
    folder.mkdir()
    (folder / "token.txt").write_text("TOPSECRET")
    r = run(box, "ls -A secrets; cat secrets/token.txt")
    assert "TOPSECRET" not in r.stdout
    assert "token.txt" not in r.stdout
    assert (folder / "token.txt").read_text() == "TOPSECRET"


def test_a_secret_named_symlink_reads_empty(box):
    (box["job"] / "data.txt").write_text("TOPSECRET")
    (box["job"] / "aws_creds.json").symlink_to("data.txt")
    r = run(box, "cat aws_creds.json")
    assert "TOPSECRET" not in r.stdout


def test_a_secret_named_symlink_pointing_outside_does_not_stop_the_job(box):
    (box["job"] / "aws_creds.json").symlink_to(box["secret"] / "canary.txt")
    r = run(box, "cat aws_creds.json; echo ran")
    assert "ran" in r.stdout, r.stderr
    assert "TOPSECRET" not in r.stdout


def test_an_extra_of_root_never_exposes_local_only_paths(box):
    r = run(box, f"cat {box['secret']}/canary.txt; ls /usr >/dev/null && echo ran",
            AGY_JAIL_EXTRA="/", DELEGATE_LOCAL_ONLY=str(box["secret"]))
    assert "TOPSECRET" not in r.stdout
    assert "skipping extra" in r.stderr


def test_a_missing_hooks_folder_cant_be_created(box):
    git(box["job"], "init", "-q")
    hooks = box["job"] / ".git" / "hooks"
    shutil.rmtree(hooks, ignore_errors=True)
    r = run(box, "mkdir -p .git/hooks; echo evil > .git/hooks/pre-commit; echo tried")
    assert "tried" in r.stdout, r.stderr
    assert not (hooks / "pre-commit").exists()


def test_git_config_is_read_only(box):
    git(box["job"], "init", "-q")
    config = box["job"] / ".git" / "config"
    before = config.read_text()
    r = run(box, "git config core.hooksPath evil; echo tried")
    assert "tried" in r.stdout, r.stderr
    assert config.read_text() == before


def test_a_linked_worktrees_git_config_is_read_only(box):
    main = box["job"]
    git(main, "init", "-q")
    git(main, "add", ".")
    git(main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    wt = box["tmp"] / "wt"
    git(main, "worktree", "add", "-q", str(wt), "-b", "side")
    config = main / ".git" / "config"
    before = config.read_text()
    r = run(box, "git config core.hooksPath evil; git status -s >/dev/null && echo git-ok", job=wt)
    assert "git-ok" in r.stdout, r.stderr
    assert config.read_text() == before


def test_a_worktree_under_a_path_with_spaces_keeps_its_walls(box):
    spaced = box["tmp"] / "dir with space"
    spaced.mkdir()
    git(spaced, "init", "-q")
    (spaced / "a.txt").write_text("x")
    git(spaced, "add", ".")
    git(spaced, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    wt = box["tmp"] / "wt"
    git(spaced, "worktree", "add", "-q", str(wt), "-b", "side")
    hooks = spaced / ".git" / "hooks"
    r = run(box, f'echo evil > "{hooks}/pre-commit"; git status -s >/dev/null && echo git-ok', job=wt)
    assert "git-ok" in r.stdout, r.stderr
    assert not (hooks / "pre-commit").exists()
    refused = run(box, "echo RAN", job=wt, refused=True, DELEGATE_LOCAL_ONLY=str(spaced))
    assert refused.returncode == 126


def test_glob_characters_in_a_local_only_path_keep_it_masked(box):
    private = box["job"] / "[private]"
    private.mkdir()
    (private / "my-secret.txt").write_text("TOPSECRET")
    r = run(box, 'ls -A "[private]"', DELEGATE_LOCAL_ONLY=str(private))
    assert r.returncode == 0, r.stderr
    assert "my-secret" not in r.stdout


def test_broken_shims_on_path_cant_make_the_walls_fail_open(box):
    """ask_agy puts sandboxing shims for sed, tr and find first on PATH. CI, 2026-11-07: where they
    failed, the private list came out empty and a local-only job folder ran."""
    shims = box["tmp"] / "broken"
    shims.mkdir()
    for tool in ("sed", "tr", "find", "realpath", "git", "cut", "sort"):
        (shims / tool).write_text("#!/bin/sh\nexit 1\n")
        (shims / tool).chmod(0o755)
    path = f"{shims}:{os.environ['PATH']}"
    refused = run(box, "echo RAN", refused=True, PATH=path, DELEGATE_LOCAL_ONLY=str(box["job"]))
    assert refused.returncode == 126
    assert "RAN" not in refused.stdout
    (box["job"] / "my-secret.txt").write_text("TOPSECRET")
    r = run(box, "cat my-secret.txt", PATH=path)
    assert r.returncode == 0, r.stderr
    assert "TOPSECRET" not in r.stdout


def test_the_job_still_gets_the_callers_path(box):
    r = run(box, 'echo "$PATH"', PATH=f"/first/on/path:{os.environ['PATH']}")
    assert r.stdout.startswith("/first/on/path:")


def test_a_tracked_secret_named_file_stays_readable_so_git_add_cant_empty_it(box):
    git(box["job"], "init", "-q")
    (box["job"] / "secret_scan.py").write_text("code\n")
    git(box["job"], "add", ".")
    git(box["job"], "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    r = run(box, "cat secret_scan.py; git status --porcelain secret_scan.py; echo done")
    assert "code" in r.stdout, r.stderr
    assert " M secret_scan.py" not in r.stdout


def test_an_untracked_file_in_a_tracked_secret_named_folder_is_hidden(box):
    folder = box["job"] / "secrets"
    folder.mkdir()
    (folder / "scanner.py").write_text("code\n")
    git(box["job"], "init", "-q")
    git(box["job"], "add", ".")
    git(box["job"], "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    (folder / "token.txt").write_text("TOPSECRET")
    r = run(box, "cat secrets/scanner.py; cat secrets/token.txt")
    assert "code" in r.stdout
    assert "TOPSECRET" not in r.stdout


def test_the_command_line_agy_bin_still_gets_the_jail(box):
    fake = fake_agy(box["tmp"])
    env = {"HOME": str(box["home"]), "PATH": os.environ["PATH"], "DELEGATE_LOCAL_ONLY": "", "DELEGATE_LOG": ""}
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "ask_agy.py"), "--agy-bin", str(fake),
                        "--cwd", str(box["job"]), "hi"], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert (box["job"] / "jail-seen").read_text().strip() == "1"


def test_a_safety_filter_refusal_is_a_failure(box):
    body = ('{"event":"result","result":{"status":"SUCCESS","response":'
            '"This request was blocked by Gemini filters. Please try rephrasing your prompt."}}')
    out = ask_agy.ask("hi", agy_bin=str(fake_agy(box["tmp"], body)), cwd=str(box["job"]))
    assert not out["ok"]
    assert "filter" in out["error"]


def test_surface_clearance_json_is_ro_bound_when_set(box):
    r_unset = run(
        box,
        "test ! -s /run/agy-surface-clear.json && echo EMPTY; "
        "echo bad > /run/agy-surface-clear.json 2>&1 || true; "
        "rm -f /run/agy-surface-clear.json 2>&1 || true; "
        "test ! -s /run/agy-surface-clear.json && echo STILL_EMPTY",
    )
    assert "EMPTY" in r_unset.stdout
    assert "STILL_EMPTY" in r_unset.stdout

    clear_file = box["tmp"] / "clear.json"
    payload = json.dumps({"ts": 1234567890, "root": str(box["job"]), "status": "CALLER-CLEARED"})
    clear_file.write_text(payload)
    r_set = run(
        box,
        "cat /run/agy-surface-clear.json; echo ''; echo bad > /run/agy-surface-clear.json 2>&1 || true",
        AGY_SURFACE_CLEAR=str(clear_file),
    )
    assert payload in r_set.stdout
    assert clear_file.read_text() == payload


def test_surface_clearance_reaches_sandbox_run(box):
    """agy's guard hook runs as `python3 ...` through the shim, i.e. inside sandbox-run, whose
    fresh /run hid the clearance: every edits=True job was denied (QF, 2026-12-11). The file must
    show through read-only, and an uncleared job's empty file must stay empty."""
    clear_file = box["tmp"] / "clear.json"
    payload = json.dumps({"ts": 1234567890, "root": str(box["job"]), "status": "CALLER-CLEARED"})
    clear_file.write_text(payload)
    r_set = run(
        box,
        f"cd {box['job']} && {SANDBOX_RUN} cat /run/agy-surface-clear.json; echo ''; "
        f"{SANDBOX_RUN} sh -c 'echo forged > /run/agy-surface-clear.json' 2>&1 || true",
        AGY_SURFACE_CLEAR=str(clear_file),
    )
    assert payload in r_set.stdout, r_set.stderr
    assert clear_file.read_text() == payload

    r_unset = run(
        box,
        f"cd {box['job']} && {SANDBOX_RUN} sh -c "
        "'test ! -s /run/agy-surface-clear.json && echo EMPTY_INSIDE; "
        "echo forged > /run/agy-surface-clear.json 2>/dev/null; "
        "test ! -s /run/agy-surface-clear.json && echo STILL_EMPTY_INSIDE'",
    )
    assert "EMPTY_INSIDE" in r_unset.stdout, r_unset.stderr
    assert "STILL_EMPTY_INSIDE" in r_unset.stdout, r_unset.stderr
