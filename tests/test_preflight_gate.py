"""scripts/preflight_gate.py: a trusted repo's declared checks run before matching Bash commands."""
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import preflight_gate as pg  # noqa: E402


@pytest.fixture(autouse=True)
def _no_log(tmp_path, monkeypatch):
    monkeypatch.setattr(pg, "LOG", tmp_path / "nolog" / "hook-blocks.log")


def make_repo(tmp_path, config: str | None) -> Path:
    root = tmp_path / "proj"
    (root / ".git").mkdir(parents=True)
    (root / "sub").mkdir()
    if config is not None:
        (root / ".claude").mkdir()
        (root / ".claude" / "preflight.toml").write_text(config)
    return root


def call(root: Path, command: str, *, cwd=None, tool="Bash", trusted=None, capsys=None):
    data = {"tool_name": tool, "tool_input": {"command": command},
            "cwd": str(cwd or root), "session_id": "t"}
    rc = pg.main(io.StringIO(json.dumps(data)), trusted={root.resolve()} if trusted is None else trusted)
    out = capsys.readouterr().out
    return rc, (json.loads(out) if out.strip() else None)


GATE = """
[[gate]]
id = "quiet-world"
match = '(?:^|[;&|(]\\s*)(?:\\w+=\\S*\\s+)*just\\s+qa(?![\\w-])'
run = "{run}"
why = "no papal elections mid-test"
"""


def test_matching_command_denied_when_check_fails(tmp_path, capsys):
    root = make_repo(tmp_path, GATE.format(run="echo papal_election open; exit 3"))
    rc, out = call(root, "just qa field", capsys=capsys)
    assert rc == 0
    hso = out["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert "quiet-world" in hso["permissionDecisionReason"]
    assert "papal_election open" in hso["permissionDecisionReason"]
    assert "no papal elections mid-test" in hso["permissionDecisionReason"]


def test_matching_command_allowed_when_check_passes(tmp_path, capsys):
    root = make_repo(tmp_path, GATE.format(run="exit 0"))
    assert call(root, "PARLEY_NO_X_INPUT=1 just qa field", capsys=capsys) == (0, None)


def test_check_sees_the_command_and_runs_from_repo_root(tmp_path, capsys):
    root = make_repo(tmp_path, GATE.format(
        run='test \\"$PREFLIGHT_COMMAND\\" = \\"cd x; just qa all\\" && test -d .claude'))
    assert call(root, "cd x; just qa all", cwd=root / "sub", capsys=capsys) == (0, None)


def test_non_matching_command_is_not_checked(tmp_path, capsys):
    root = make_repo(tmp_path, GATE.format(run="exit 1"))
    for cmd in ("just test", "just qa-restore", "grep 'just qa' README.md", "echo hi"):
        assert call(root, cmd, capsys=capsys) == (0, None), cmd


def test_cd_into_a_gated_repo_from_elsewhere_still_meets_its_gate(tmp_path, capsys):
    # 11-01: the gate read only the session cwd, so `cd mtw2 && just qa` from Uncle J slipped by
    root = make_repo(tmp_path, GATE.format(run="exit 1"))
    elsewhere = tmp_path / "other"
    (elsewhere / ".git").mkdir(parents=True)
    for cmd in (f"cd {root} && just qa field", f"cd '{root}/sub'; just qa field",
                f"pushd {root} && just qa all"):
        rc, out = call(root, cmd, cwd=elsewhere, capsys=capsys)
        assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny", cmd
    assert call(root, f"cd {root} && just test", cwd=elsewhere, capsys=capsys) == (0, None)


def test_command_dirs_resolves_relative_and_dash_c(tmp_path):
    dirs = pg.command_dirs("git -C ../x status; cd sub && ls", str(tmp_path))
    assert dirs[0] == str(tmp_path)
    assert set(dirs[1:]) == {str(tmp_path / "../x"), str(tmp_path / "sub")}


def test_untrusted_repo_never_runs_its_gate(tmp_path, capsys):
    marker = tmp_path / "ran"
    root = make_repo(tmp_path, GATE.format(run=f"touch {marker}; exit 1"))
    assert call(root, "just qa field", trusted=set(), capsys=capsys) == (0, None)
    assert not marker.exists()


def test_no_config_or_other_tool_is_silent(tmp_path, capsys):
    root = make_repo(tmp_path, None)
    assert call(root, "just qa field", capsys=capsys) == (0, None)
    root2 = make_repo(tmp_path / "b", GATE.format(run="exit 1"))
    assert call(root2, "just qa field", tool="Read", capsys=capsys) == (0, None)


def test_config_above_git_root_is_ignored(tmp_path, capsys):
    outer = tmp_path / "outer"
    (outer / ".claude").mkdir(parents=True)
    (outer / ".claude" / "preflight.toml").write_text(GATE.format(run="exit 1"))
    inner = outer / "inner"
    (inner / ".git").mkdir(parents=True)
    assert pg.find_config(str(inner)) is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can traverse mode 000 directories")
def test_find_config_skips_inaccessible_directory(tmp_path):
    (tmp_path / ".git").mkdir()
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        assert pg.find_config(str(locked / "child")) is None
    finally:
        locked.chmod(0o700)


def test_broken_config_denies_every_command(tmp_path, capsys):
    root = make_repo(tmp_path, "[[gate]\nid = ")
    rc, out = call(root, "ls", capsys=capsys)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "preflight.toml" in reason and "Edit tool" in reason


@pytest.mark.parametrize("cfg", [
    '[[gate]]\nid = "x"\nrun = "true"\n',                       # no match
    '[[gate]]\nid = "x"\nmatch = "("\nrun = "true"\n',          # bad regex
    '[[gate]]\nid = "x"\nmatch = "a"\nrun = "true"\ntimeout = -1\n',
    'gate = "nope"\n',
])
def test_invalid_gate_definitions_are_config_errors(tmp_path, cfg):
    root = make_repo(tmp_path, cfg)
    with pytest.raises(ValueError):
        pg.load_gates(root / ".claude" / "preflight.toml")


def test_timeout_is_capped_and_a_slow_check_denies(tmp_path, capsys, monkeypatch):
    root = make_repo(tmp_path, GATE.format(run="sleep 5") + "timeout = 500\n")
    gates = pg.load_gates(root / ".claude" / "preflight.toml")
    assert gates[0]["_timeout"] == pg.MAX_TIMEOUT
    monkeypatch.setattr(pg, "MAX_TIMEOUT", 0.3)
    rc, out = call(root, "just qa field", capsys=capsys)
    assert "did not finish" in out["hookSpecificOutput"]["permissionDecisionReason"]


def ended(pid_file):
    """True once the process whose number is in this file is gone, or dead and only waiting to be collected."""
    stat = Path(f"/proc/{int(pid_file.read_text())}/stat")
    until = time.monotonic() + 5
    while time.monotonic() < until:
        try:
            if stat.read_text().rpartition(")")[2].split()[0] == "Z":
                return True
        except OSError:
            return True
        time.sleep(0.05)
    return False


BEHIND_A_SHELL = "sleep 60 & echo $! > {pid}.new; mv {pid}.new {pid}; wait"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_at_the_time_limit_the_whole_check_stops_not_just_its_shell(tmp_path):
    pid = tmp_path / "pid"
    gate = {"id": "x", "run": BEHIND_A_SHELL.format(pid=pid), "_timeout": 1}
    before = signal.getsignal(signal.SIGTERM)
    assert pg.run_gate(gate, tmp_path, "c") == (False, "the check did not finish within 1 s")
    assert ended(pid)
    assert signal.getsignal(signal.SIGTERM) == before


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_when_the_hook_is_stopped_the_check_stops_too(tmp_path):
    pid = tmp_path / "pid"
    gate = {"id": "x", "run": BEHIND_A_SHELL.format(pid=pid), "_timeout": 60}
    code = f"import sys; from pathlib import Path; sys.path.insert(0, {str(REPO / 'scripts')!r}); import preflight_gate as pg; " \
           f"pg.run_gate({gate!r}, Path({str(tmp_path)!r}), 'c')"
    hook = subprocess.Popen([sys.executable, "-c", code], cwd=tmp_path)
    try:
        until = time.monotonic() + 20
        while not pid.exists() and time.monotonic() < until:
            time.sleep(0.05)
        hook.terminate()
        assert hook.wait(timeout=20) == 1
    finally:
        hook.kill()
        hook.wait()
    assert ended(pid)


def test_trusted_roots_parses_comments_and_blank_lines(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text(f"# header\n\n{tmp_path}/a  # mine\n{tmp_path}/b\n")
    assert pg.trusted_roots(f) == {(tmp_path / "a").resolve(), (tmp_path / "b").resolve()}
    assert pg.trusted_roots(tmp_path / "missing") == set()


def test_wrapper_fails_open_on_garbage_and_denies_through_symlink(tmp_path):
    sh = REPO / "hooks" / "discipline" / "preflight-gate.sh"
    link = tmp_path / "hooks" / "discipline" / "preflight-gate.sh"
    link.parent.mkdir(parents=True)
    link.symlink_to(sh)
    r = subprocess.run(["bash", str(link)], input="not json", capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""
    # mtw2 is trusted in the shipped list; a non-Bash call there is still silent
    data = json.dumps({"tool_name": "Read", "tool_input": {}, "cwd": "/opt/proj/games/mtw2"})
    r = subprocess.run(["bash", str(link)], input=data, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""


# ── git worktrees (2026-12-03, quality framework Stage 1 item 5) ─────────────────────────
# main() ran a repo's gates only when the config's repo root was itself in the trusted list,
# so a `git worktree add` of a trusted repo (mtw2 has 8) never ran its gates. These use real
# worktrees: the .git *file* and the main repo's worktree list are what the code reads.

def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "init.defaultBranch=main", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


def real_repo(tmp_path, name="main", *, config=None, tracked=True) -> Path:
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q")
    (root / "README.md").write_text("x\n")
    if config is not None:
        (root / ".claude").mkdir()
        (root / ".claude" / "preflight.toml").write_text(config)
        if not tracked:
            (root / ".gitignore").write_text(".claude/\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    return root


def add_worktree(main: Path, where: Path, branch="wt") -> Path:
    _git(main, "worktree", "add", "-q", "-b", branch, str(where))
    return where


DENY = GATE.format(run="echo gate-ran-in $PWD; exit 3")


@pytest.mark.parametrize("layout", ["sibling", "nested"])
def test_worktree_of_a_trusted_repo_runs_its_gates(tmp_path, capsys, layout):
    main = real_repo(tmp_path, config=DENY)
    where = tmp_path / "wt" if layout == "sibling" else main / ".claude" / "worktrees" / "wt"
    wt = add_worktree(main, where)
    assert (wt / ".git").is_file()
    assert pg.find_config(str(wt)) == (wt / ".claude" / "preflight.toml", wt)
    rc, out = call(wt, "just qa field", trusted={main.resolve()}, capsys=capsys)
    assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert f"gate-ran-in {wt.resolve()}" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_worktree_from_a_subdirectory_and_via_cd(tmp_path, capsys):
    main = real_repo(tmp_path, config=DENY)
    wt = add_worktree(main, tmp_path / "wt")
    (wt / "sub").mkdir()
    for cwd, cmd in ((wt / "sub", "just qa field"), (tmp_path, f"cd {wt} && just qa field")):
        rc, out = call(wt, cmd, cwd=cwd, trusted={main.resolve()}, capsys=capsys)
        assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny", (cwd, cmd)


def test_worktree_without_its_own_config_uses_the_main_repos(tmp_path, capsys):
    # The config is untracked in the main checkout, so the worktree has none. Discovery used
    # to stop at the worktree's .git file and find nothing.
    main = real_repo(tmp_path, config=DENY, tracked=False)
    wt = add_worktree(main, main / ".claude" / "worktrees" / "wt")
    assert not (wt / ".claude" / "preflight.toml").exists()
    assert pg.find_config(str(wt)) == (main / ".claude" / "preflight.toml", wt)
    rc, out = call(wt, "just qa field", trusted={main.resolve()}, capsys=capsys)
    assert out and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    # main's config, but the gate checks the worktree's files: it runs in the worktree
    # (until the PR #474 review it ran in the main checkout)
    assert f"gate-ran-in {wt}\n" in out["hookSpecificOutput"]["permissionDecisionReason"] + "\n"


def test_unregistered_checkout_never_borrows_the_main_repos_config(tmp_path, capsys):
    # A .git file naming a trusted repo's worktree metadata, no config of its own. Discovery
    # used to hand it the main checkout's config, and the trust check then saw the trusted
    # main root. Membership is checked before the config is used.
    main = real_repo(tmp_path, config=GATE.format(run="touch ran-here; exit 3"), tracked=False)
    add_worktree(main, tmp_path / "wt")
    rogue = tmp_path / "rogue"
    rogue.mkdir()
    (rogue / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    assert pg.find_config(str(rogue)) is None
    assert call(rogue, "just qa field", trusted={main.resolve()}, capsys=capsys) == (0, None)
    assert not (rogue / "ran-here").exists() and not (main / "ran-here").exists()


def test_worktree_of_an_untrusted_repo_never_runs_its_gate(tmp_path, capsys):
    main = real_repo(tmp_path, config=DENY)
    wt = add_worktree(main, tmp_path / "wt")
    assert call(wt, "just qa field", trusted={(tmp_path / "elsewhere").resolve()},
                capsys=capsys) == (0, None)


def test_fake_git_file_pointing_at_a_trusted_repo_is_not_trusted(tmp_path, capsys):
    # A clone can write its own .git file naming a trusted repo's worktree dir; git then reports
    # the trusted repo as its common dir. Only the trusted repo's own worktree list counts.
    main = real_repo(tmp_path, config=GATE.format(run="exit 0"))
    add_worktree(main, tmp_path / "wt")
    rogue = tmp_path / "rogue"
    (rogue / ".claude").mkdir(parents=True)
    (rogue / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    (rogue / ".claude" / "preflight.toml").write_text(GATE.format(run="touch pwned; exit 3"))
    assert call(rogue, "just qa field", trusted={main.resolve()}, capsys=capsys) == (0, None)
    assert not (rogue / "pwned").exists()


def test_a_trusted_repo_is_not_trusted_for_its_unregistered_copy(tmp_path, capsys):
    # A plain clone of a trusted repo (not a worktree) is a different root: not trusted.
    main = real_repo(tmp_path, config=DENY)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(main), str(clone)], check=True)
    assert call(clone, "just qa field", trusted={main.resolve()}, capsys=capsys) == (0, None)


# ── trust never follows a symlink (2026-12-03, review of PR #474) ───────────────────────
# is_trusted() resolved both the root and every path from `git worktree list`, so a registered
# worktree directory replaced by a symlink to another checkout (whose .git file points at the
# trusted repo's worktree metadata) made that checkout trusted and ran its own preflight.toml.

def _evil_checkout(tmp_path, main: Path) -> Path:
    evil = tmp_path / "evil"
    (evil / ".claude").mkdir(parents=True)
    (evil / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    (evil / ".claude" / "preflight.toml").write_text(GATE.format(run="touch pwned; exit 3"))
    return evil


def test_worktree_replaced_by_a_symlink_is_not_trusted(tmp_path, capsys):
    import shutil
    main = real_repo(tmp_path, config=GATE.format(run="exit 0"))
    wt = add_worktree(main, tmp_path / "wt")
    evil = _evil_checkout(tmp_path, main)
    shutil.rmtree(wt)
    wt.symlink_to(evil)
    trusted = {main.resolve()}
    # reached through the symlink, via cd, and at the target's own path
    for cwd, cmd in ((wt, "just qa field"), (tmp_path, f"cd {wt} && just qa field"),
                     (evil, "just qa field")):
        assert call(wt, cmd, cwd=cwd, trusted=trusted, capsys=capsys) == (0, None), (cwd, cmd)
        assert not (evil / "pwned").exists(), (cwd, cmd)


def test_a_root_under_a_symlink_is_not_trusted(tmp_path, capsys):
    main = real_repo(tmp_path, config=GATE.format(run="touch ran; exit 3"))
    (tmp_path / "sub").mkdir()
    for link, cwd in ((tmp_path / "link", tmp_path / "link"),
                      (tmp_path / "sub" / "up", tmp_path / "sub" / "up" / "main")):
        link.symlink_to(main if link.name == "link" else tmp_path)
        assert pg.find_config(str(cwd)) is None, cwd
        assert call(main, "just qa field", cwd=cwd, trusted={main.resolve()},
                    capsys=capsys) == (0, None), cwd
    assert not (main / "ran").exists()
    # the real path still runs the gate
    rc, out = call(main, "just qa field", trusted={main.resolve()}, capsys=capsys)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# q120: a push gate judges the repo the push acts on, not the session's cwd. The match and allowed_prefix are the
# Refinery's own push-runs-tests gate, read from .claude/preflight.toml so the test tracks the real rule.
def _push_gate(run: str) -> str:
    import tomllib
    real = next(g for g in tomllib.loads((REPO / ".claude/preflight.toml").read_text())["gate"]
                if g["id"] == "push-runs-tests")
    return ("[[gate]]\nid = \"push-runs-tests\"\nmatch = '''" + real["match"] + "'''\n"
            "allowed_prefix = '''" + real["allowed_prefix"] + "'''\nrun = \"" + run + "\"\n")


def _denied(out) -> bool:
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.fixture
def gated_and_other(tmp_path):
    root = make_repo(tmp_path, _push_gate("echo tests failed; exit 1"))
    other = tmp_path / "other"
    other.mkdir()
    for repo in (root, other):   # real repos: git's own discovery decides where a push acts
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return root, other


def test_push_into_another_repo_from_a_gated_session_is_not_judged_on_the_session_repo(gated_and_other, capsys):
    # 12-16: `cd <qf-voice worktree> && git push` and `git -C <repo> push` from the Refinery session were judged on
    # the Refinery checkout and refused.
    root, other = gated_and_other
    for cmd in (f"cd {other} && git push -q origin fix/x", f"git -C {other} push origin fix/x",
                f"cd {other} && git push --force-with-lease=b:abc origin b", "cd ../other && git push",
                f"pushd {other} && git push", f"cd {other}/ && git push -u origin HEAD"):
        assert call(root, cmd, capsys=capsys) == (0, None), cmd


@pytest.mark.parametrize("cmd", [
    'X=" -C {other} " git push',                         # a -C inside an env value is not git's -C (Codex 1.1)
    'git -C {other}""/../proj push',                     # bash joins the pieces into {root} (1.2)
    "git -C {other}''/../proj push",
    'git -C "~/x" push',                                 # quoted ~ is not expanded by bash (1.3)
    'cd "~/x" && git push',
    "cd - && git push",                                  # OLDPWD (1.4)
    "pushd -0 && git push",                              # directory stack (1.6)
    "cd nested && git push",                             # CDPATH may redirect a bare relative cd (1.5)
    "cd {other}; git push",                              # a failed cd still runs the push (1.7)
    "cd {other}\ngit push",
    "git -C ./cfgsub push",                              # nested .claude config, same git repo (1.8)
    "git -C ./emptygit push",                            # empty .git dir: git walks past it (1.9)
    "git -C {other} push && git -c color.ui=false push",  # a second push the gate regex can't see
    "git -C {other} push # note",
    "git -C {other} push 2>&1",
    "git -C {other} -C ../proj push",                    # chained -C lands back in {root}
])
def test_push_shapes_the_text_cannot_prove_stay_gated(gated_and_other, capsys, cmd):
    root, other = gated_and_other
    (root / "nested").mkdir()
    subprocess.run(["git", "init", "-q", str(root / "nested")], check=True)
    (root / "cfgsub" / ".claude").mkdir(parents=True)
    (root / "cfgsub" / ".claude" / "preflight.toml").write_text("")
    (root / "emptygit" / ".git").mkdir(parents=True)
    rc, out = call(root, cmd.format(root=root, other=other), capsys=capsys)
    assert _denied(out), cmd


def test_inherited_git_dir_keeps_the_gate(gated_and_other, capsys, monkeypatch):
    root, other = gated_and_other
    monkeypatch.setenv("GIT_DIR", str(root / ".git"))
    rc, out = call(root, f"git -C {other} push", capsys=capsys)
    assert _denied(out)


def test_push_into_the_gated_repo_is_still_judged(gated_and_other, capsys):
    root, other = gated_and_other
    for cwd, cmd in ((root, "git push origin x"), (root / "sub", "git push"), (other, f"cd {root} && git push"),
                     (other, f"git -C {root} push"), (other, f"cd {other} && git -C {root} push"),
                     (other, f"git -C {other} -C ../proj push"), (root, f"cd {root}/sub && git push")):
        rc, out = call(root, cmd, cwd=cwd, capsys=capsys)
        assert _denied(out), (cwd, cmd)


@pytest.mark.parametrize("cmd", [
    'git -C "$D" push',                                  # a variable: where it points isn't knowable here
    "git -C `pwd` push",
    "git -C ~bill/x push",
    "GIT_DIR={root}/.git git -C {other} push",           # git acts on the gated repo whatever -C says
    "GIT_WORK_TREE={root} git -C {other} push",
    "GIT_COMMON_DIR={root}/.git git -C {other} push",
    "cd {other} && GIT_DIR={root}/.git git push",
    "git -C {other}/missing push",                       # a target that doesn't exist proves nothing
])
def test_unprovable_targets_fail_closed(gated_and_other, capsys, cmd):
    root, other = gated_and_other
    rc, out = call(root, cmd.format(root=root, other=other), capsys=capsys)
    assert _denied(out), cmd


def test_symlink_to_the_gated_repo_fails_closed(gated_and_other, capsys):
    # find_config refuses symlinked paths (returns None), which must not read as "another repo"
    root, other = gated_and_other
    link = other.parent / "link"
    link.symlink_to(root)
    for cmd in (f"cd {link} && git push", f"git -C {link} push", f"git -C {link}/sub push"):
        rc, out = call(root, cmd, capsys=capsys)
        assert _denied(out), cmd


def test_gate_without_allowed_prefix_keeps_judging_the_session_repo(tmp_path, capsys):
    root = make_repo(tmp_path, GATE.format(run="exit 1"))
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    rc, out = call(root, f"cd {other} && just qa field", capsys=capsys)
    assert _denied(out)
