"""~/qfbg: William's own-login break-glass (12-19). Unit tests with a fake Gitea; the wrapper runs for real (bash + git).

tests/test_qfbg_real_gitea.py runs the same flow against the real Gitea 28.4.0 image.
"""
import ctypes
import hashlib
import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_bg"))
import make_qfbg  # noqa: E402
import qfbg  # noqa: E402
from scripts.qf_merge import make_qfmc  # noqa: E402

PINNED_RELS = make_qfbg.MANIFEST_FILES
# The commit the byte-identical render test compares against: make_qfmc.py as on main before this change.
MAKE_QFMC_BASE = "362751b"


def pinned_from_tree():
    return {rel: (ROOT / rel).read_bytes() for rel in PINNED_RELS}


# ---- fake Gitea + tty -------------------------------------------------------------------------------------------

class Tty(io.StringIO):
    def __init__(self, lines):
        super().__init__()
        self.lines = lines   # shared: each open_tty() continues where the last stopped
        self.prompts = []

    def write(self, text):
        self.prompts.append(text)
        return len(text)

    def readline(self):
        return self.lines.pop(0) + "\n" if self.lines else ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def env(monkeypatch, tmp_path):
    import signal
    saved = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP)}
    monkeypatch.setattr(qfbg, "lock_path", lambda: tmp_path / "state" / "qfbg.lock")
    yield from _env(monkeypatch)
    for n, h in saved.items():
        signal.signal(n, h)


def _env(monkeypatch):
    pinned = pinned_from_tree()
    q = qfbg.load("qfmc_t", qfbg.QFMC, pinned, ROOT)
    bg = qfbg.load("break_glass_t", qfbg.BREAK_GLASS, pinned, ROOT)
    f = SimpleNamespace(tokens=[{"id": 1, "name": "keep-me"}, {"id": 2, "name": "qf-bg-20261218000000000000"}],
                        serial=10, calls=[], otps=[], bg_argv=None, bg_token=None, bg_rc=0, bg_raise=False,
                        live=set(), out=[])
    tty_lines = ["pw-secret", ""]   # password, TOTP (2FA off); tests replace for 2FA on

    def api(auth, method, path, body=None, missing=False, probe=False, otp=None):
        f.calls.append((method, path.split("?")[0]))
        f.otps.append(otp)
        if path.startswith("/users/bill/tokens"):
            assert auth.startswith("Basic "), "token endpoints need basic auth"
            if method == "GET":
                return [dict(t) for t in f.tokens]
            if method == "POST":
                f.serial += 1
                f.tokens.append({"id": f.serial, "name": body["name"]})
                assert body["scopes"] == ["write:repository", "read:user"]
                f.live.add("tok-secret")
                return {"id": f.serial, "name": body["name"], "sha1": "tok-secret"}
            if method == "DELETE":
                tid = int(path.rsplit("/", 1)[1])
                f.tokens = [t for t in f.tokens if t["id"] != tid]
                if tid == f.serial:
                    f.live.discard("tok-secret")
                return True
        if path == "/user":
            if auth == "token tok-secret" and "tok-secret" in f.live:
                return {"login": "bill"}
            raise q.ApplyError("Gitea HTTP 401")
        raise AssertionError(path)

    def bg_main(argv):
        f.bg_argv = argv
        f.bg_token = bg.get_token("https://gitea.home.arpa")
        if f.bg_raise:
            raise RuntimeError("boom tok-secret")
        return f.bg_rc

    monkeypatch.setattr(q, "api", api)
    monkeypatch.setattr(q, "report", lambda *parts: f.out.append(" ".join(map(str, parts))))
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    monkeypatch.setattr(bg, "main", bg_main)
    monkeypatch.setattr(qfbg, "no_dump", lambda: f.calls.append(("no_dump",)))
    monkeypatch.delenv("GITEA_URL", raising=False)
    holder = {"lines": tty_lines}
    monkeypatch.setattr(q, "open_tty", lambda path="/dev/tty": Tty(holder["lines"]))
    monkeypatch.setattr(qfbg.getpass, "getpass", lambda prompt, stream: stream.readline().rstrip("\n"))
    yield SimpleNamespace(q=q, bg=bg, f=f, tty=holder)


def args(*argv):
    return qfbg.parse(list(argv))


def test_full_run_sweeps_stale_mints_runs_deletes(env):
    f = env.f
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 0
    assert f.bg_argv[:2] == ["bill/r", "7"] and f.bg_argv[-2:] == ["--head", "a" * 40]
    assert "own login" in f.bg_argv[2]
    assert f.bg_token == "tok-secret", "break_glass got the minted token, not git credential fill"
    assert [t["name"] for t in f.tokens] == ["keep-me"], "stale qf-bg-* and this run's token gone; others kept"
    assert any("deleted stale token qf-bg-20261218000000000000" in o for o in f.out)
    assert any("gone: GET /user with it answers 401" in o for o in f.out)
    assert f.calls.index(("no_dump",)) < f.calls.index(("POST", "/users/bill/tokens"))
    assert os.environ["GITEA_URL"] == env.q.URL
    assert not env.q._secrets


def test_token_deleted_when_break_glass_fails_or_raises(env):
    f = env.f
    f.bg_rc = 2
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 2
    assert [t["name"] for t in f.tokens] == ["keep-me"]
    f.bg_raise = True
    env.tty["lines"] = ["pw-secret", ""]
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 1
    assert [t["name"] for t in f.tokens] == ["keep-me"]
    assert not any("tok-secret" in o or "pw-secret" in o for o in f.out)


def test_two_factor_uses_a_fresh_code_per_request(env, monkeypatch):
    f = env.f
    clock = {"t": 1000.0}
    monkeypatch.setattr(env.q.time, "time", lambda: clock["t"])
    monkeypatch.setattr(qfbg.time, "time", lambda: clock["t"])
    monkeypatch.setattr(env.q.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    # password, login code (list), stale delete code, mint code, final delete code
    env.tty["lines"] = ["pw-secret", "111111", "222222", "333333", "444444"]
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 0
    api_calls = [c for c in f.calls if len(c) == 2]
    token_otps = [o for (m, p), o in zip(api_calls, f.otps) if p.startswith("/users/bill/tokens")]
    assert token_otps == ["111111", "222222", "333333", "444444"]
    # windows align to Unix time: 1000 is in [990, 1020); waits end at 1021, 1051, 1081 (1-s skew margin)
    assert clock["t"] == 1081, "each later code waited for the next 30-s window"


def test_refuses_a_break_glass_without_the_hooks(env):
    del env.bg.get_token
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 1
    assert not env.f.calls, "refused before any prompt or request"


@pytest.mark.parametrize("argv", [["bill/r"], ["bill r", "7"], ["bill/r", "0"], ["bill/r", "7", "--head", "abc"],
                                  ["bill/r", "x"], ["../r", "7", "--head", "a" * 40], ["bill/..", "7", "--head", "a" * 40],
                                  ["bill/r", "7"]])
def test_bad_arguments_are_refused(argv):
    with pytest.raises(SystemExit):
        qfbg.parse(argv)


def test_no_dump_turns_dumpable_off():
    code = ("import ctypes, sys; sys.path.insert(0, sys.argv[1]); import qfbg; qfbg.no_dump(); "
            "print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))")
    out = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts" / "qf_bg")], capture_output=True, text=True)
    assert out.stdout.strip() == "0", out


def test_running_the_file_directly_is_refused():
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "qf_bg" / "qfbg.py"), "bill/r", "7"],
                         capture_output=True, text=True)
    assert out.returncode == 1 and "pinned wrapper" in out.stderr


def test_break_glass_still_has_the_hooks_qfbg_needs():
    bg = qfbg.load("break_glass_hooks", qfbg.BREAK_GLASS, pinned_from_tree(), ROOT)
    assert callable(bg.get_token) and callable(bg.main)


# ---- the wrapper, real bash + git ------------------------------------------------------------------------------

STUB = b'''import hashlib, sys
print("STUB", sorted(PINNED), sys.argv[1:])
print("BG", hashlib.sha256(PINNED["docs/quality-framework/break_glass.py"]).hexdigest())
'''


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def _repo(tmp_path, stub=STUB):
    repo = tmp_path / "repo"
    for rel in PINNED_RELS + (make_qfbg.TEMPLATE,):
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(stub if rel == make_qfbg.SCRIPT else (ROOT / rel).read_bytes())
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    return repo


def _wrapper(repo, tmp_path):
    text = make_qfbg.render(repo)
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    text = text.replace("[[ $(id -un) == bill ]] || exit 1", f"[[ $(id -un) == {user} ]] || exit 1", 1)
    text = text.replace("log=/home/bill/.local/state/quality-framework/william-run.log",
                        f"log={tmp_path}/state/run.log", 1)
    path = tmp_path / "qfbg"
    path.write_text(text)
    return path


def _run(wrapper, *argv):
    return subprocess.run(["bash", str(wrapper), *argv], capture_output=True, text=True)


def test_wrapper_passes_only_verified_bytes(tmp_path):
    repo = _repo(tmp_path)
    res = _run(_wrapper(repo, tmp_path), "bill/r", "7", "--head", "b" * 40)
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"STUB {sorted(PINNED_RELS)} ['bill/r', '7', '--head', '{'b' * 40}']" in res.stdout
    bg_sha = hashlib.sha256((ROOT / "docs/quality-framework/break_glass.py").read_bytes()).hexdigest()
    assert "BG " + bg_sha in res.stdout
    assert "=== START QFBG" in res.stdout and "=== DONE QFBG rc=0 (ok)" in res.stdout


@pytest.mark.parametrize("rel", PINNED_RELS)
def test_tampered_pinned_file_refused_before_any_prompt(tmp_path, rel):
    repo = _repo(tmp_path)
    wrapper = _wrapper(repo, tmp_path)
    target = repo / rel
    target.write_bytes(target.read_bytes() + b"\n# tampered\n")
    res = _run(wrapper, "bill/r", "7", "--head", "c" * 40)
    assert res.returncode != 0 and "QFBG checkout mismatch" in res.stdout and "STUB" not in res.stdout
    # committed tamper (clean tree, moved HEAD) is refused too
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "tamper")
    res = _run(wrapper, "bill/r", "7", "--head", "c" * 40)
    assert res.returncode != 0 and "QFBG checkout mismatch: HEAD" in res.stdout and "STUB" not in res.stdout


@pytest.mark.parametrize("argv", [[], ["bill/r"], ["bill/r", "7", "x"], ["bill/r", "07x"], ["bill/r", "7", "--head", "z"],
                                  ["../x", "7", "--head", "a" * 40], ["bill/r", "7", "--head", "a" * 40, "more"],
                                  ["bill/r", "7"], ["bill/..", "7", "--head", "a" * 40]])
def test_wrapper_bad_arguments_exit_2(tmp_path, argv):
    repo = _repo(tmp_path)
    res = _run(_wrapper(repo, tmp_path), *argv)
    assert res.returncode == 2 and "STUB" not in res.stdout


def test_make_qfmc_render_is_byte_identical_to_main(tmp_path):
    """CASCADE: generalizing build() must not change ~/qfmc. Compare with make_qfmc.py at MAKE_QFMC_BASE."""
    old = subprocess.run(["git", "-C", str(ROOT), "show", f"{MAKE_QFMC_BASE}:scripts/qf_merge/make_qfmc.py"],
                         capture_output=True)
    if old.returncode:
        pytest.skip(f"commit {MAKE_QFMC_BASE} not in this clone")
    namespace = {"__name__": "make_qfmc_base"}
    exec(compile(old.stdout, "make_qfmc_base.py", "exec"), namespace)
    repo = tmp_path / "qrepo"
    for rel in make_qfmc.MANIFEST_FILES + ("scripts/qf_merge/qfmc-wrapper.sh",):
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / rel).read_bytes())
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    assert make_qfmc.build(repo) == namespace["build"](repo)


# ---- review 12-19 ----------------------------------------------------------------------------------------------

def test_a_second_run_is_refused_while_one_holds_the_lock(env):
    held = qfbg.run_lock()
    try:
        assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 1
        assert not [c for c in env.f.calls if len(c) == 2], "no prompt, no request, no sweep"
    finally:
        held.close()
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 0


def test_sweep_reads_every_page(env):
    f = env.f
    f.tokens = [{"id": i, "name": f"other-{i}"} for i in range(100, 150)] + [{"id": 2, "name": "qf-bg-old"}]
    real = env.q.api

    def paged(auth, method, path, body=None, **kw):
        if method == "GET" and path.startswith("/users/bill/tokens?"):
            page = int(path.rsplit("page=", 1)[1])
            f.calls.append((method, path.split("?")[0]))
            f.otps.append(kw.get("otp"))
            return [dict(t) for t in f.tokens[(page - 1) * 50:page * 50]]
        return real(auth, method, path, body, **kw)

    env.q.api = paged
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 0
    assert "qf-bg-old" not in [t["name"] for t in f.tokens]
    assert any("deleted stale token qf-bg-old" in o for o in f.out)


def test_sigterm_mid_run_still_deletes_the_token(env):
    import signal
    f = env.f

    def killed(argv):
        os.kill(os.getpid(), signal.SIGTERM)
        raise AssertionError("not reached")

    env.bg.main = killed
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), env.q, env.bg) == 1
    assert [t["name"] for t in f.tokens] == ["keep-me"]
    assert any("qfbg failed: KeyboardInterrupt" in o for o in f.out)


def test_network_error_on_the_check_still_warns(env):
    q = env.q
    real = q.api

    def flaky(auth, method, path, body=None, **kw):
        if path == "/user":
            raise OSError("network down")
        return real(auth, method, path, body, **kw)

    q.api = flaky
    assert qfbg.run(args("bill/r", "7", "--head", "a" * 40), q, env.bg) == 0
    assert any("may still be live; the next bash ~/qfbg deletes" in o for o in env.f.out)


@pytest.mark.parametrize("script", ["scripts/qf_bg/make_qfbg.py", "scripts/qf_merge/make_qfmc.py"])
def test_make_builds_in_a_fresh_checkout_without_the_env_var(tmp_path, script):
    """12-19: make_qfbg imported make_qfmc, whose .pyc dirtied the fresh worktree, and build() then refused it."""
    repo = tmp_path / "fresh"
    rels = set(make_qfbg.MANIFEST_FILES) | set(make_qfmc.MANIFEST_FILES) | {
        make_qfbg.TEMPLATE, "scripts/qf_merge/qfmc-wrapper.sh", "scripts/qf_bg/make_qfbg.py",
        "scripts/qf_merge/make_qfmc.py"}
    for rel in sorted(rels):
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / rel).read_bytes())
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
    out = subprocess.run([sys.executable, script], cwd=repo, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert str(repo) in out.stdout and "@ROOT@" not in out.stdout
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--ignored"],
                            capture_output=True, text=True).stdout
    assert status == "", f"{script} left files in the checkout: {status}"
