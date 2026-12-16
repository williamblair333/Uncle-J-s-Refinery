"""QF 3.4b: William's signed re-check row (synthetic keys only; no figure repository content).

The real key is William's FIDO ed25519-sk key, which requires touch and user verification. These tests use a throwaway
plain ed25519 key made in tmp_path, only as a fixture: verification is the same for both key types.
"""

import base64
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from test_recheck import BASE, HEAD, PR, REPO, env, fake_reviewer, rc, reply, run_plan  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen")

TREE = "1" * 40
OTHER_TREE = "2" * 40


@pytest.fixture
def real_policy_rule():
    """Requested by tests that must run under the real allowed_signers rule."""


real_policy = pytest.mark.usefixtures("real_policy_rule")


@pytest.fixture(autouse=True)
def plain_fixture_key_allowed(request, monkeypatch):
    """The end-to-end tests sign with a plain ed25519 key (no hardware here). The real rule refuses plain keys,
    so those tests stand in a check that accepts the fixture key. Tests marked @real_policy keep the real rule."""
    if "real_policy_rule" not in request.fixturenames:
        real = rc.allowed_signers_ok
        monkeypatch.setattr(rc, "allowed_signers_ok", lambda p: p is not None and Path(p).is_file()
                            and "william" in Path(p).read_text())
        monkeypatch.setattr(rc, "_real_allowed_signers_ok", real, raising=False)
        # Plain fixture keys carry no sk flags (touch/PIN), so the flags check is stood in too.
        monkeypatch.setattr(rc, "sig_user_verified", lambda sig: True, raising=False)


def sk_line(keytype="sk-ssh-ed25519@openssh.com",
            options='namespaces="qf-recheck"', principal="william",
            blob_type=None, application=b"ssh:"):
    """A synthetic security-key public key line: the parse needs no hardware."""
    def s(b):
        return len(b).to_bytes(4, "big") + b
    body = s((blob_type or keytype).encode()) + s(b"\x01" * 32) + s(application)
    parts = [principal] + ([options] if options else []) + [keytype, base64.b64encode(body).decode(), "w@yk"]
    return " ".join(parts) + "\n"


def make_key(tmp_path, name="k"):
    key = tmp_path / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key


def allowed_for(tmp_path, key, principal="william", namespace="qf-recheck"):
    path = tmp_path / "william.allowed_signers"
    pub = (key.parent / (key.name + ".pub")).read_text().split()
    path.write_text(f'{principal} namespaces="{namespace}" {pub[0]} {pub[1]}\n')
    return path


def trees_file(tmp_path, trees):
    path = tmp_path / "trees.txt"
    path.write_text("".join(f"040000 tree {sha}\tfigures/{name}\n" for name, sha in trees.items()))
    return path


def sign(tmp_path, key, figure, verdict="PASS", code="-", pr=PR, tree=TREE, repo=REPO, namespace="qf-recheck"):
    wdir = tmp_path / "william"
    wdir.mkdir(exist_ok=True)
    txt = wdir / f"{pr}-{figure}.txt"
    txt.write_bytes(rc.william_statement(repo, pr, figure, tree, verdict, code))
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace, str(txt)],
                   check=True, capture_output=True)
    return wdir


def check_with_william(env, led, plan_file, wdir, allowed, trees):
    args = ["check", "--config", str(env.config), "--quota-ledger", str(env.cfg["quota_ledger"]),
            "--ledger", str(led), "--repo", REPO, "--pr", str(PR), "--base", BASE, "--head", HEAD,
            "--figures-root", str(env.figures), "--plan-json", str(plan_file),
            "--william-dir", str(wdir), "--allowed-signers", str(allowed), "--trees", str(trees)]
    return rc.main(args)


def checks(led):
    return [r for r in rc.Ledger(led).read() if r["kind"] == "check"]


# --- the statement --------------------------------------------------------------------------------------

def test_statement_is_one_fixed_line():
    got = rc.william_statement(REPO, PR, "a", TREE, "PASS", "-")
    assert got == f"qf-recheck-william/1|{REPO}|{PR}|a|{TREE}|PASS|-\n".encode()
    assert rc.parse_statement(got) == {"repo": REPO, "pr": PR, "figure": "a", "tree": TREE,
                                      "verdict": "PASS", "code": "-"}


@pytest.mark.parametrize("verdict,code", [
    ("PASS", "numeral-extra"),   # a PASS carries no code
    ("FAIL", "-"),               # a FAIL needs a fail code
    ("FAIL", "unsure"),          # William is the one who settles unsure
    ("ERROR", "checker-down"),   # William never writes ERROR
    ("PASS", "free text"),
])
def test_statement_refuses_verdicts_outside_the_rules(verdict, code):
    with pytest.raises(rc.RecheckError):
        rc.william_statement(REPO, PR, "a", TREE, verdict, code)


@pytest.mark.parametrize("data", [
    b"",
    b"qf-recheck-william/1|o/r|7|a|" + b"1" * 40 + b"|PASS|-",          # no newline
    b"qf-recheck-william/2|o/r|7|a|" + b"1" * 40 + b"|PASS|-\n",        # unknown version
    b"qf-recheck-william/1|o/r|7|a|" + b"1" * 40 + b"|PASS|-|x\n",      # extra field
    b"qf-recheck-william/1|o/r|7|../a|" + b"1" * 40 + b"|PASS|-\n",     # bad name
    b"qf-recheck-william/1|o/r|07|a|" + b"1" * 40 + b"|PASS|-\n",       # non-canonical PR
    b"qf-recheck-william/1|o/r|7|a|" + b"1" * 40 + b"|PASS|-\n\n",      # trailing data
])
def test_parse_statement_is_strict(data):
    with pytest.raises(rc.RecheckError):
        rc.parse_statement(data)


def test_record_rules_for_william():
    base = {"kind": "check", "ts": 1765530000, "repo": REPO, "pr": PR, "base": BASE, "head": HEAD,
            "nonce": "ab" * 16, "seed": "d" * 64, "n": 1, "k": 1, "population": ["a"], "figure": "a",
            "checker": "william", "numerals": "yes", "exploded": "-", "sheet": "-", "verdict": "PASS",
            "code": "-", "prompt": "-"}
    rc.validate_record(base)
    for bad in ({"prompt": "f" * 64}, {"verdict": "ERROR", "code": "checker-down"}):
        with pytest.raises(rc.RecheckError):
            rc.validate_record(dict(base, **bad))
    rc.validate_record(dict(base, checker="-", numerals="-", verdict="ERROR", code="william-bad"))


# --- the key rule: only William's security key may sign --------------------------------------------------

@real_policy
@pytest.mark.parametrize("text", [
    sk_line(),
    sk_line(keytype="sk-ecdsa-sha2-nistp256@openssh.com"),
    sk_line() + sk_line(keytype="sk-ecdsa-sha2-nistp256@openssh.com"),  # spare key
    sk_line(application=b"ssh:qf-recheck"),
    "# William's YubiKey\n\n" + sk_line(),
])
def test_allowed_signers_accepts_only_security_keys(tmp_path, text):
    path = tmp_path / "allowed"
    path.write_text(text)
    assert rc.allowed_signers_ok(path)


@real_policy
@pytest.mark.parametrize("text", [
    "",                                                                  # no key at all
    "# only a comment\n",
    sk_line(options=None),                                              # no namespace restriction
    sk_line() + sk_line(options=None),                                   # spare without the namespace
    sk_line(options="verify-required"),                  # ssh-keygen: "bad options: unknown key option"
    sk_line(options='namespaces="qf-recheck",verify-required'),
    sk_line(options='verify-required,namespaces="qf-recheck"'),
    sk_line(options='namespaces="qf-recheck",no-touch-required'),        # touch switched off
    sk_line(options='cert-authority,namespaces="qf-recheck"'),
    sk_line(options='namespaces="git"'),
    sk_line(options='namespaces="qf-recheck,git"'),
    sk_line(principal="william,other"),
    sk_line(principal="*"),
    sk_line(principal="someone"),
    sk_line(blob_type="ssh-ed25519"),                                    # line says sk, key blob says plain
    sk_line() + "william ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEB\n",
    "william ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEB\n",
    "william sk-ssh-ed25519@openssh.com not-base64!\n",
])
def test_allowed_signers_refuses_anything_else(tmp_path, text):
    path = tmp_path / "allowed"
    path.write_text(text)
    assert not rc.allowed_signers_ok(path)


def test_spare_key_verifies_and_removing_a_line_revokes_it(tmp_path):
    a, b = make_key(tmp_path, "a"), make_key(tmp_path, "b")
    allowed = tmp_path / "william.allowed_signers"
    lines = [f'william namespaces="qf-recheck" {key.with_suffix(".pub").read_text()}' for key in (a, b)]
    allowed.write_text("".join(lines))
    data = rc.william_statement(REPO, PR, "fig", TREE, "PASS", "-")

    def signature(key):
        statement = key.with_suffix(".txt")
        statement.write_bytes(data)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", "qf-recheck", str(statement)],
                       check=True, capture_output=True)
        return key.with_suffix(".txt.sig")

    sig_a, sig_b = signature(a), signature(b)
    assert rc._verify_bytes(data, sig_a, allowed)
    assert rc._verify_bytes(data, sig_b, allowed)

    allowed.write_text(lines[1])
    assert not rc._verify_bytes(data, sig_a, allowed)
    assert rc._verify_bytes(data, sig_b, allowed)


@real_policy
def test_allowed_signers_symlink_or_missing_is_refused(tmp_path):
    real = tmp_path / "real"
    real.write_text(sk_line())
    link = tmp_path / "link"
    link.symlink_to(real)
    assert not rc.allowed_signers_ok(link) and not rc.allowed_signers_ok(tmp_path / "none")


@real_policy
def test_plain_key_signature_is_error_under_the_real_rule(env, capsys, tmp_path):
    # A valid signature from a plain key (one any session could hold) must never count.
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a")
    with fake_reviewer(env.sock, []) as reqs:
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {"a": TREE})) == 2
    assert reqs == [] and capsys.readouterr().out == "a ERROR william-bad\n"


@real_policy
def test_well_formed_sk_line_reaches_ssh_keygen(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.write_text(sk_line())
    seen = []
    monkeypatch.setattr(rc, "_verify_bytes", lambda data, sig, allowed: seen.append(allowed) or False)
    wdir = tmp_path / "w"
    wdir.mkdir()
    (wdir / f"{PR}-a.txt").write_bytes(rc.william_statement(REPO, PR, "a", TREE, "PASS", "-"))
    (wdir / f"{PR}-a.txt.sig").write_text("sig")
    got = rc.william_check(wdir, allowed, {"a": TREE}, REPO, PR, "a")
    assert seen == [allowed] and got["code"] == "william-bad"  # the fake verify says no


# --- the check step -------------------------------------------------------------------------------------

def test_signed_pass_is_recorded_without_a_model_call(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a")
    with fake_reviewer(env.sock, []) as reqs:
        rc_ = check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                 trees_file(tmp_path, {"a": TREE}))
    assert rc_ == 0 and reqs == []
    assert capsys.readouterr().out == "a PASS -\n"
    rec = checks(led)[-1]
    assert (rec["checker"], rec["verdict"], rec["code"], rec["prompt"]) == ("william", "PASS", "-", "-")


def test_signed_fail_is_recorded_as_his_fail(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a", verdict="FAIL", code="numeral-missing")
    with fake_reviewer(env.sock, []) as reqs:
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {"a": TREE})) == 1
    assert reqs == [] and capsys.readouterr().out == "a FAIL numeral-missing\n"
    assert checks(led)[-1]["checker"] == "william"


@pytest.mark.parametrize("case", ["other-key", "other-pr", "other-repo", "namespace", "no-allowed",
                                  "no-sig", "edited", "principal"])
def test_bad_statement_is_error_and_never_falls_back(env, capsys, tmp_path, case):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    allowed = allowed_for(tmp_path, key, principal="someone" if case == "principal" else "william")
    signer = make_key(tmp_path, "other") if case == "other-key" else key
    kw = {"pr": PR + 1} if case == "other-pr" else {"repo": "x/y"} if case == "other-repo" else {}
    if case == "namespace":
        kw["namespace"] = "git"
    wdir = sign(tmp_path, signer, "a", **kw)
    if kw.get("pr"):  # a statement for another PR, put where this PR's would be
        (wdir / f"{PR + 1}-a.txt").rename(wdir / f"{PR}-a.txt")
        (wdir / f"{PR + 1}-a.txt.sig").rename(wdir / f"{PR}-a.txt.sig")
    if case == "no-allowed":
        allowed.unlink()
    if case == "no-sig":
        (wdir / f"{PR}-a.txt.sig").unlink()
    if case == "edited":
        txt = wdir / f"{PR}-a.txt"
        txt.write_bytes(txt.read_bytes().replace(b"|PASS|", b"|FAIL|").replace(b"|-\n", b"|numeral-extra\n"))
    with fake_reviewer(env.sock, []) as reqs:
        assert check_with_william(env, led, plan_file, wdir, allowed, trees_file(tmp_path, {"a": TREE})) == 2
    assert reqs == [] and capsys.readouterr().out == "a ERROR william-bad\n"
    rec = checks(led)[-1]
    assert (rec["checker"], rec["verdict"], rec["code"]) == ("-", "ERROR", "william-bad")


def test_symlinked_statement_is_error(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a")
    real = tmp_path / "real.txt"
    (wdir / f"{PR}-a.txt").rename(real)
    (wdir / f"{PR}-a.txt").symlink_to(real)
    with fake_reviewer(env.sock, []):
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {"a": TREE})) == 2
    assert capsys.readouterr().out == "a ERROR william-bad\n"


def test_stale_statement_goes_back_to_the_model(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a", tree=TREE)
    good = {"numerals": "yes", "code": "-", "reason": "ok"}
    with fake_reviewer(env.sock, [reply(good)]) as reqs:
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {"a": OTHER_TREE})) == 0
    assert len(reqs) == 1 and capsys.readouterr().out == "a PASS -\n"
    assert checks(led)[-1]["checker"].startswith("heretic@")


def test_statement_for_an_undrawn_or_unlisted_figure_changes_nothing(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "zz")  # not in this PR's sample
    good = {"numerals": "yes", "code": "-", "reason": "ok"}
    with fake_reviewer(env.sock, [reply(good)]) as reqs:
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {"a": TREE})) == 0
    assert len(reqs) == 1 and capsys.readouterr().out == "a PASS -\n"


def test_missing_william_inputs_mean_the_model_checks(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    good = {"numerals": "yes", "code": "-", "reason": "ok"}
    with fake_reviewer(env.sock, [reply(good)]) as reqs:
        assert check_with_william(env, led, plan_file, tmp_path / "none", tmp_path / "none.allowed",
                                  tmp_path / "none.trees") == 0
    assert len(reqs) == 1


def test_figure_missing_from_trees_is_error(env, capsys, tmp_path):
    env.make_figure("a")
    led, plan_file = run_plan(env, capsys, ["a/x"])
    key = make_key(tmp_path)
    wdir = sign(tmp_path, key, "a")
    with fake_reviewer(env.sock, []):
        assert check_with_william(env, led, plan_file, wdir, allowed_for(tmp_path, key),
                                  trees_file(tmp_path, {})) == 2
    assert capsys.readouterr().out == "a ERROR william-bad\n"


def test_william_pass_clears_the_repo_failed_figure():
    fail = {"kind": "check", "ts": 1, "repo": REPO, "pr": PR, "base": BASE, "head": HEAD, "nonce": "ab" * 16,
            "seed": "d" * 64, "n": 1, "k": 1, "population": ["a"], "figure": "a",
            "checker": "heretic@" + "e" * 12, "numerals": "unsure", "exploded": "-", "sheet": "-",
            "verdict": "FAIL", "code": "unsure", "prompt": "f" * 64}
    ok = dict(fail, ts=2, checker="william", numerals="yes", verdict="PASS", code="-", prompt="-")
    got = rc.plan([fail, ok], REPO, PR + 1, BASE, "ab" * 16, ["a", "b", "c", "d", "e", "f"])
    assert got["mode"] == "sample" and len(got["sample"]) == 2  # 1 in 5 of 6, nothing forced in


def test_read_trees_parses_real_git_output_and_drops_quoted_names(tmp_path):
    repo = tmp_path / "r"
    for name in ("a", "b.v2", "with space", "tab\tname"):
        (repo / "figures" / name).mkdir(parents=True)
        (repo / "figures" / name / "SOURCE.md").write_text(name)
    (repo / "figures" / "loose.txt").write_text("not a folder")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "x"], check=True)
    out = tmp_path / "trees.txt"
    out.write_text(subprocess.run(git[:3] + ["ls-tree", "HEAD", "figures/"], check=True, capture_output=True,
                                  text=True).stdout)
    want = {n: subprocess.run(git[:3] + ["rev-parse", f"HEAD:figures/{n}"], check=True, capture_output=True,
                              text=True).stdout.strip() for n in ("a", "b.v2", "with space")}
    # git quotes the tab name ("figures/tab\tname"), so it can't match: such a figure can't be settled by William.
    assert rc.read_trees(out) == want


# --- the sign side (William's tool; a plain key here, his sk key in real use) ---------------------------

def test_william_sign_writes_a_statement_that_verifies(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "figures" / "a").mkdir(parents=True)
    (repo / "figures" / "a" / "SOURCE.md").write_text("x\n")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "x"], check=True)
    tree = subprocess.run(git[:3] + ["rev-parse", "HEAD:figures/a"], check=True, capture_output=True,
                          text=True).stdout.strip()
    key = make_key(tmp_path)
    out = repo / ".quality" / "recheck-william"
    assert rc.main(["william-sign", "--repo-dir", str(repo), "--repo", REPO, "--pr", str(PR), "--figure", "a",
                    "--verdict", "PASS", "--code", "-", "--key", str(key), "--out-dir", str(out)]) == 0
    txt = out / f"{PR}-a.txt"
    assert rc.parse_statement(txt.read_bytes())["tree"] == tree
    assert rc.verify_william(txt, out / f"{PR}-a.txt.sig", allowed_for(tmp_path, key))
    assert str(key) not in capsys.readouterr().out


# --- the PIN: ssh-keygen can't demand it in allowed_signers, so the signature's own sk flags must show it ----

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "proof-key-a"


def sshsig(path, flags=0x05, sigtype=b"sk-ssh-ed25519@openssh.com", rest=None, magic=b"SSHSIG",
           version=1, trailing=b"", armor=True):
    """A synthetic armored SSHSIG: only the layout the flags parser reads, no real signature."""
    def s(b):
        return len(b).to_bytes(4, "big") + b
    tail = rest if rest is not None else bytes([flags]) + (7).to_bytes(4, "big")
    inner = s(sigtype) + s(b"\x00" * 64) + tail
    blob = magic + version.to_bytes(4, "big") + s(b"pk") + s(b"qf-recheck") + s(b"") + s(b"sha512") \
        + s(inner) + trailing
    b64 = base64.b64encode(blob).decode()
    body = "\n".join(b64[i:i + 70] for i in range(0, len(b64), 70))
    path.write_text(f"-----BEGIN SSH SIGNATURE-----\n{body}\n-----END SSH SIGNATURE-----\n" if armor else body)
    return path


def _fixture_wdir(tmp_path):
    wdir = tmp_path / "w"
    wdir.mkdir()
    for name in ("37-memweave.txt", "37-memweave.txt.sig"):
        shutil.copy(FIXTURE / name, wdir / name)
    tree = (FIXTURE / "37-memweave.txt").read_text().split("|")[4]
    return wdir, {"memweave": tree}


@real_policy
def test_williams_real_key_a_signature_counts(tmp_path):
    # William's key A signed proof PR #37 (anatomy-lab 7f5bb9b5eade). Real ssh-keygen, no stub.
    wdir, trees = _fixture_wdir(tmp_path)
    allowed = tmp_path / "william.allowed_signers"
    shutil.copy(FIXTURE / "william.allowed_signers", allowed)
    got = rc.william_check(wdir, allowed, trees, "bill/anatomy-lab", 37, "memweave")
    assert got is not None and (got["checker"], got["verdict"]) == ("william", "PASS")


@real_policy
def test_real_signature_against_a_verify_required_line_is_refused(tmp_path):
    wdir, trees = _fixture_wdir(tmp_path)
    allowed = tmp_path / "william.allowed_signers"
    allowed.write_text((FIXTURE / "william.allowed_signers").read_text()
                       .replace('namespaces="qf-recheck"', 'namespaces="qf-recheck",verify-required'))
    assert rc.william_check(wdir, allowed, trees, "bill/anatomy-lab", 37, "memweave")["code"] == "william-bad"


@real_policy
def test_real_fixture_signature_has_touch_and_pin():
    assert rc.sig_user_verified(FIXTURE / "37-memweave.txt.sig")


@pytest.mark.parametrize("kwargs, ok", [
    ({}, True),                                                     # touch + PIN
    ({"flags": 0x25}, True),                                        # plus other bits
    ({"sigtype": b"sk-ecdsa-sha2-nistp256@openssh.com"}, True),
    ({"flags": 0x01}, False),                                       # touch, no PIN
    ({"flags": 0x04}, False),                                       # PIN, no touch
    ({"flags": 0x00}, False),
    ({"sigtype": b"ssh-ed25519"}, False),                           # not a security key
    ({"rest": b"\x05\x00\x00\x00"}, False),                         # counter cut short
    ({"rest": b"\x05\x00\x00\x00\x07\x00"}, False),                 # extra byte in the signature
    ({"trailing": b"\x00"}, False),                                 # data after the signature
    ({"magic": b"SSHSIX"}, False),
    ({"version": 2}, False),
    ({"armor": False}, False),
])
@real_policy
def test_flags_parser(tmp_path, kwargs, ok):
    assert rc.sig_user_verified(sshsig(tmp_path / "sig", **kwargs)) is ok


@real_policy
def test_flags_parser_refuses_junk_symlink_and_missing(tmp_path):
    junk = tmp_path / "junk"
    junk.write_text("-----BEGIN SSH SIGNATURE-----\nAAAAjunkjunkjunk\n-----END SSH SIGNATURE-----\n")
    link = tmp_path / "link"
    link.symlink_to(sshsig(tmp_path / "real"))
    assert not rc.sig_user_verified(junk)
    assert not rc.sig_user_verified(link)
    assert not rc.sig_user_verified(tmp_path / "missing")


@real_policy
def test_touch_only_signature_is_william_bad(tmp_path, monkeypatch):
    # Even when ssh-keygen says the signature is good, no PIN flag means it doesn't count.
    allowed = tmp_path / "allowed"
    allowed.write_text(sk_line())
    monkeypatch.setattr(rc, "_verify_bytes", lambda data, sig, allowed: True)
    wdir = tmp_path / "w"
    wdir.mkdir()
    (wdir / f"{PR}-a.txt").write_bytes(rc.william_statement(REPO, PR, "a", TREE, "PASS", "-"))
    sshsig(wdir / f"{PR}-a.txt.sig", flags=0x01)
    assert rc.william_check(wdir, allowed, {"a": TREE}, REPO, PR, "a")["code"] == "william-bad"
    sshsig(wdir / f"{PR}-a.txt.sig", flags=0x05)
    assert rc.william_check(wdir, allowed, {"a": TREE}, REPO, PR, "a")["checker"] == "william"


@real_policy
def test_signature_swapped_between_checks_doesnt_count(tmp_path, monkeypatch):
    # ssh-keygen and the flag check read one snapshot: replacing the file mid-check changes nothing.
    allowed = tmp_path / "allowed"
    allowed.write_text(sk_line())
    wdir = tmp_path / "w"
    wdir.mkdir()
    (wdir / f"{PR}-a.txt").write_bytes(rc.william_statement(REPO, PR, "a", TREE, "PASS", "-"))
    original = sshsig(wdir / f"{PR}-a.txt.sig", flags=0x01)   # touch only
    seen = []

    def verify_then_swap(data, sig, allowed):
        seen.append(Path(sig))
        sshsig(original, flags=0x05)                          # swapped for a PIN-flagged one
        return True

    monkeypatch.setattr(rc, "_verify_bytes", verify_then_swap)
    assert rc.william_check(wdir, allowed, {"a": TREE}, REPO, PR, "a")["code"] == "william-bad"
    assert seen and seen[0] != original
