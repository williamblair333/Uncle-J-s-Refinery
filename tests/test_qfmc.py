from types import SimpleNamespace

import ast
import base64
import contextlib
import io
import json
import os
import select
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.qf_merge import qfmc as q

REAL_API = q.api  # captured before setUp patches q.api with the fake Gitea
REAL_SUDO = q.sudo
ROOT = Path(__file__).resolve().parents[1]


class LazyPinned(dict):
    """Stands in for the wrapper's PINNED bytes: config/* from the test's own dir when it wrote one, else the repo."""

    def __init__(self, config):
        super().__init__()
        self.config = config

    def get(self, rel, default=None):
        local = self.config / rel.split("/", 1)[1] if rel.startswith("config/") else None
        path = local if local is not None and local.is_file() else ROOT / rel
        return path.read_bytes() if path.is_file() else default


class RealTTY(unittest.TestCase):
    """12-18 12:09: open("/dev/tty", "r+") raised io.UnsupportedOperation (a tty is not
    seekable) before any prompt; the FakeTTY tests below patch the opener and never met it."""

    def test_no_builtin_open_of_dev_tty(self):
        # Every terminal open goes through open_tty(): no open(...), io.open(...) or
        # Path(...).open(...) names the terminal as a literal (os.open is the safe one).
        def literals(call):
            values = [a.value for a in call.args if isinstance(a, ast.Constant)]
            return values + [k.value.value for k in call.keywords if isinstance(k.value, ast.Constant)]

        tree = ast.parse(Path(q.__file__).read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "open":
                found = literals(node)
            elif (isinstance(func, ast.Attribute) and func.attr == "open"
                  and not (isinstance(func.value, ast.Name) and func.value.id == "os")):
                found = literals(node) + (literals(func.value) if isinstance(func.value, ast.Call) else [])
            else:
                continue
            assert "/dev/tty" not in found, ast.unparse(node)

    def test_open_tty_prompts_and_reads_on_a_real_pty(self):
        def read_until(fd, marker):
            seen, deadline = b"", time.monotonic() + 5
            while marker not in seen and time.monotonic() < deadline:
                if select.select([fd], [], [], 0.2)[0]:
                    chunk = os.read(fd, 1024)
                    if not chunk:
                        break
                    seen += chunk
            return seen

        master, slave = os.openpty()
        try:
            with q.open_tty(os.ttyname(slave)) as tty:
                tty.write("code: ")  # no flush, tty still open: write_through must deliver it
                seen = read_until(master, b"code: ")
                assert b"code: " in seen, seen
                os.write(master, b"123456\n")
                assert tty.readline() == "123456\n"
        finally:
            os.close(master)
            os.close(slave)


class Tests(unittest.TestCase):
    def replace(self, obj, name, value):
        change = patch.object(obj, name, value)
        change.start()
        self.addCleanup(change.stop)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tmp_path = Path(directory.name)
        self.output = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.output))
        self.slept = []  # probe retry waits are recorded, never really slept

        def bounded_sleep(seconds):
            assert 0 < seconds <= 30, seconds
            self.slept.append(seconds)

        self.replace(q.time, "sleep", bounded_sleep)
        self.enterContext(contextlib.redirect_stderr(self.output))
        self.config = tmp_path   # config/* files a test writes stand in for the wrapper's pinned copies
        self.replace(q, "_pinned", LazyPinned(tmp_path))
        (tmp_path / "qf-drift-repos.txt").write_text("demo\n")
        self.replace(q.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="bill"))
        self.real_authenticate = q.authenticate
        self.real_verify_admin = q.verify_admin
        self.replace(q, "verify_admin", lambda session: None)  # stubbed with authenticate below
        self.replace(q, "authenticate", lambda: q.Session("token " + q.remember("admin-secret")))
        self.dumpable_off = []
        self.replace(q, "no_dump", lambda: self.dumpable_off.append(True))   # never on the pytest process
        self.replace(q.secrets, "token_urlsafe", lambda n: "password-secret")
        f = SimpleNamespace(commands=[], requests=[], auth_requests=[], merged=False, tokens=[], bill_tokens=[],
                            files={}, trace=[], results=[], installs=[], default="main", bad=False, fail=None,
                            serial=0, bill_serial=0, bill_password="bill-pw-secret",
                            merger_password="initial-merger-password", otp_enabled=True,
                            valid_otps={"111111", "222222", "333333"}, used_otps=set(),
                            session_tokens={"admin-secret": {"user": "bill", "is_admin": True,
                                                             "scopes": ["write:admin", "write:repository", "read:user"]},
                                            # the OAuth access token: Gitea gives the app's grant full scope
                                            "bill-oauth-secret": {"user": "bill", "is_admin": True,
                                                                  "scopes": ["write:admin", "write:repository",
                                                                             "write:user"]}},
                            merger_token_values={})
        f.result = (405, "Changed protected files")
        f.rules = {}
        f.access = {}
        f.probe_repo = None
        f.override = {}
        f.existing = True
        f.timer_on = False

        def sudo(*args, **kwargs):
            f.commands.append(args)
            if args[0] == "mktemp":
                return SimpleNamespace(stdout=(args[-1].replace("XXXXXX", "abcdef") + "\n").encode())
            if args[0] == "find":
                return SimpleNamespace(stdout=b"archive\n" if any(
                    p.startswith(q.STATE + "-removed-") for p in f.files) else b"")
            if args[0] == "install":
                f.files[args[-1]] = b""
            if args[0] == "mv":
                src, dest = args[-2:]
                for path in list(f.files):
                    if path == src or path.startswith(src + "/"):
                        f.files[dest + path[len(src):]] = f.files.pop(path)
            if args[0] == "install" and "data" in kwargs:
                f.files[args[-1]] = kwargs["data"]
                f.installs.append((args, kwargs["data"]))
            if args[0] == "cat":
                return SimpleNamespace(returncode=0, stdout=f.files[args[-1]])
            if args[:2] == ("systemctl", "is-active"):
                return SimpleNamespace(returncode=getattr(f, "active_status", 0 if f.timer_on else 3))
            if args[0] == "stat" and args[-1] in f.files:
                return SimpleNamespace(returncode=0, stdout=b"ci-qfgate 600 regular file\n")
            if args[0] == "test":
                return SimpleNamespace(returncode=int(not (args[-1] in f.files or any(
                    p.startswith(args[-1] + "/") for p in f.files))))
            if args[0] == "rm":
                for path in args[2:]:
                    f.files.pop(path, None)
            if "enable" in args:
                f.trace.append("enable")
                f.timer_on = True
            if args[:2] == ("systemctl", "disable"):
                f.timer_on = False
            if args[-1] == q.STATE + "/token" and args[0] == "install":
                assert kwargs["data"] == b"token-secret"
            return SimpleNamespace(returncode=0, stdout=b"")

        def fail_http(code):
            q.report("Gitea HTTP", code)
            raise q.ApplyError(f"Gitea HTTP {code}")

        def check_basic(auth, expected_user):
            if not auth.startswith("Basic "):
                fail_http(401)
            user, pw = base64.b64decode(auth[6:]).decode().split(":", 1)
            if user != expected_user:
                fail_http(401)
            expected_pw = f.bill_password if user == "bill" else f.merger_password
            if pw != expected_pw:
                fail_http(401)

        def check_token_scope(auth, method, path):
            kind, _, value = auth.partition(" ")
            if kind not in ("token", "Bearer"):
                fail_http(401)
            tok = f.session_tokens.get(value) or f.merger_token_values.get(value)
            if tok is None:
                fail_http(401)
            # No exemption for the merger's GET /user: real Gitea 28.4.0 answers 403 without
            # read:user (proven on the live image 12-18; the old exemption hid the 12:34 failure).
            level = "read" if method == "GET" else "write"
            if path.startswith("/admin"):
                cat = "admin"
            elif path.startswith("/repos"):
                cat = "repository"
            elif path == "/user" or path.startswith("/users/"):
                cat = "user"
            else:
                cat = None
            if cat:
                scopes = tok["scopes"]
                if f"{level}:{cat}" not in scopes and not (level == "read" and f"write:{cat}" in scopes):
                    fail_http(403)
            return tok

        def api(auth, method, path, body=None, **kwargs):
            f.requests.append((method, path, body))
            f.auth_requests.append((auth, method, path, body, kwargs.get("otp")))
            if (method, path) == f.fail:
                raise RuntimeError
            clean_path = path.split("?")[0]
            if clean_path.startswith("/users/") and (clean_path.endswith("/tokens") or "/tokens/" in clean_path):
                target_user = clean_path.split("/")[2]
                if target_user == "bill":   # WebAuthn on (12-19): Gitea refuses basic auth for bill, and an
                    f.bill_tokens_touched = True   # OAuth token is refused here too (measured on 28.4.0)
                    fail_http(401)
                check_basic(auth, target_user)
            else:
                tok = check_token_scope(auth, method, clean_path)
            if path == "/user":
                if tok["user"] == "bill":
                    return {"login": "bill", "is_admin": tok["is_admin"]}
                assert auth == "token token-secret"
                f.trace.append("verified")
                return {"login": q.USER}
            if path == "/admin/users/bill/repos" and method == "POST":   # probe repo (12-19), Actions on like Gitea
                f.probe_repo = {"private": body["private"], "has_actions": True}
                f.trace.append("create probe repo")
                return True
            if path == "/repos/" + q.PROBE_REPO:
                if method == "DELETE":   # like Gitea: the repo's rules and collaborators go with it
                    f.probe_repo = None
                    f.rules = {k: v for k, v in f.rules.items() if not k.startswith(path + "/")}
                    f.access = {k: v for k, v in f.access.items() if not k.startswith(path + "/")}
                    f.trace.append("delete probe repo")
                    return True
                if method == "PATCH":
                    f.probe_repo.update(body)
                    return True
                if f.probe_repo is None:
                    assert kwargs.get("missing")
                    return None
                return dict(f.probe_repo)
            if path.startswith("/repos/bill/") and path.count("/") == 3:
                return {"default_branch": f.default}
            if path.startswith(q.TOKENS + "/"):
                f.trace.append("revoke")
                match = next((t for t in f.tokens if str(t["id"]) == path.split("/")[-1]), None)
                if match is None:
                    assert kwargs.get("missing")
                    return None
                f.tokens.remove(match)
                return True
            if path.split("?")[0] == q.TOKENS:
                if method == "POST":
                    f.serial += 1
                    f.tokens.append(dict(id=f.serial, name=body["name"]))
                    f.merger_token_values["token-secret"] = {"user": q.USER, "is_admin": False,
                                                             "scopes": list(body["scopes"])}
                    return dict(f.tokens[-1], sha1="token-secret")
                return [] if "page=" in path and not path.endswith("page=1") else f.tokens.copy()
            if path == "/admin/users" and method == "POST":
                f.merger_password = body["password"]
                f.existing = True  # like Gitea: the created account is visible to GET /users/<name>
                return True
            if path == "/admin/users/" + q.USER and method == "PATCH":
                f.merger_password = body["password"]
                return True
            if "/contents/" in path and method == "POST":
                f.trace.append(path.split("/contents/")[1])
            if body == {"state": "closed"}:
                f.trace.append("close")
            if "/branches/" in path and method == "DELETE":
                f.trace.append("delete")
            if path.endswith("/branch_protections/" + q.PROBE_BASE) or \
                    path == "/repos/" + q.PROBE_REPO + "/branch_protections/" + q.PROBE_MAIN:
                base = f.rules.get(path)
                if base is None:
                    assert kwargs.get("missing") and method == "GET"
                    return None
                if method == "PATCH":
                    base.update(body)
                return base.copy()
            if path.endswith("/branch_protections") and method == "POST":
                f.rules[path + "/" + body["rule_name"]] = {k: v for k, v in body.items() if k != "rule_name"}
                return True
            if "/branch_protections/" in path and not path.endswith("/main"):   # a default branch with another name
                rule = f.rules.get(path)
                if rule is None:
                    assert kwargs.get("missing") and method == "GET"
                    return None
                if method == "PATCH":
                    rule.update(body)
                    rule.update(f.override)
                return rule.copy()
            if path.endswith("/branch_protections/main"):
                if getattr(f, "missing_rule", False):
                    return None
                rule = f.rules.setdefault(path, dict(merge_whitelist_usernames=["other"],
                    required_approvals=2, protected_file_patterns="keep", enable_push=False))
                if method == "PATCH":
                    rule.update(body)
                    rule.update(f.override)
                    if f.bad:
                        rule["required_approvals"] = 0
                return rule.copy()
            if "/collaborators/" in path:
                if method == "PUT":
                    f.access[path] = body
                elif method == "DELETE":
                    if path not in f.access:
                        assert kwargs.get("missing")
                    if not getattr(f, "ignore_delete", False):
                        f.access.pop(path, None)
                return f.access.get(path.removesuffix("/permission"))
            if path.endswith("/pulls"):
                return dict(number=7, head={"sha": "checked"})
            if path.endswith("/merge"):
                assert auth == "token token-secret" and body["head_commit_id"] == "checked"
                result = f.results.pop(0) if f.results else f.result
                f.trace.append(result[0])
                return result
            if path.endswith("/pulls/7") and method == "GET":
                return {"merged": f.merged, "merge_commit_sha": "abc123"}
            if path == "/users/" + q.USER:
                return {"is_admin": False} if f.existing else None
            return True

        self.replace(q, "sudo", sudo)
        self.replace(q, "api", api)
        self.fake = f

    def test_protection_patch_only_named_fields(self):
        fake = self.fake
        assert q.main([]) == q.main(["probe"]) == q.main(["enable-timer"]) == 0
        patches = [body for method, path, body in fake.requests   # the probe repo's own toggles: its own test
                   if method == "PATCH" and "branch_protections" in path and q.PROBE_REPO not in path]
        assert patches == [dict(enable_merge_whitelist=True, merge_whitelist_usernames=["other", "bill", q.USER]),
                           dict(merge_whitelist_usernames=["other", q.USER])]
        assert sum(path.endswith("/merge") for _, path, _ in fake.requests) == 2
        assert ("systemctl", "enable", "--now", q.UNITS[0]) in fake.commands

    def test_probe_merge_success_exit_1_timer_not_enabled(self):
        fake = self.fake
        fake.result = (204, "")
        assert q.main(["apply"]) == 0
        assert q.main(["probe"]) == 1
        assert "PROTECTED-FILE PROBE MERGED: do not enable" in self.output.getvalue()
        assert not any("enable" in cmd for cmd in fake.commands)
        assert any(method == "DELETE" and "/branches/" in path for method, path, _ in fake.requests)
        assert any(body == {"state": "closed"} for _, _, body in fake.requests)

    def test_inconclusive(self):
        # 12-18 13:40 live: required checks refused the probe; only Gitea's protected-file 405 is a pass.
        for status, message in [(405, "Not all required status checks successful"), (403, "protected"),
                                (409, "protected file"), (405, "branch is protected")]:
            self.fake.result = (status, message)
            assert q.main([]) == 0
            assert q.main(["probe"]) == 1
            assert f"probe inconclusive: {status} {message}" in self.output.getvalue()
            assert not any("enable" in cmd for cmd in self.fake.commands)

    def test_merged_on_readback(self):
        self.fake.merged = True
        assert q.main([]) == 0
        assert q.main(["probe"]) == 1
        assert "PROTECTED-FILE PROBE MERGED" in self.output.getvalue()
        assert not any("enable" in cmd for cmd in self.fake.commands)
        assert not any(body == {"state": "closed"} for _, _, body in self.fake.requests)
        assert any(m == "DELETE" and "/branches/" in p for m, p, _ in self.fake.requests)

    def test_canary_access_and_rollback(self):
        f = self.fake
        f.result = (405, "CHANGED PROTECTED FILES")
        root = "/repos/" + q.CANARY
        path = root + "/collaborators/" + q.USER
        rule = root + "/branch_protections/main"
        assert q.main([]) == q.main(["probe"]) == 0
        assert f.access[path] == {"permission": "write"}
        assert f.rules[rule]["merge_whitelist_usernames"] == ["other", q.USER]
        before = f.requests[:next(i for i, (_, p, _) in enumerate(f.requests)
                                  if p.endswith("/merge"))]
        assert ("GET", path + "/permission", None) in before
        # protection(): read + readback; probe_base() in apply and again in probe mode: main's patterns
        assert before.count(("GET", rule, None)) == 4
        assert q.main(["rollback"]) == 0
        assert path not in f.access
        assert f.rules[rule]["merge_whitelist_usernames"] == ["other"]

    def test_rollback_archives_state_with_merge_log(self):
        fake = self.fake
        assert q.main([]) == 0
        fake.files[q.STATE + "/merge.log"] = b"history"
        start = len(fake.commands)
        assert q.main(["rollback"]) == 0
        [move] = [cmd for cmd in fake.commands if cmd[0] == "mv" and cmd[-2] == q.STATE]
        assert move[-2] == q.STATE
        self.assertRegex(move[-1], q.STATE + r"-removed-\d{20}$")
        assert fake.files[move[-1] + "/merge.log"] == b"history"
        assert q.STATE not in fake.files
        removed = [c for c in fake.commands[start:] if c[0] == "rm" and c[-1].startswith(q.STATE + "/")]
        assert removed == [("rm", "-f", q.STATE + "/" + q.PROOF)], "rollback deletes only the probe pass"
        assert ("DELETE", q.TOKENS + "/1", None) in fake.requests

    def test_no_secret_in_output(self):
        fake = self.fake
        assert q.main(["apply"]) == 0
        output = self.output.getvalue()
        assert "secret" not in output + repr(fake.commands)

    def test_inconclusive_scrubs_all_secrets(self):
        # probe mode never learns the merger password; it holds the merger token and bill's session token
        self.fake.result = (403, "token-secret admin-secret")
        assert q.main([]) == 0
        assert q.main(["probe"]) == 1
        assert "probe inconclusive" in self.output.getvalue()
        assert "secret" not in self.output.getvalue()

    def test_second_apply_one_token(self):
        f = self.fake
        assert q.main([]) == q.main([]) == 0
        assert len(f.tokens) == 1 and f.tokens[0]["id"] == 2
        assert "enable" not in f.trace, "apply never starts the timer"
        assert [x for x in f.trace if x in ("verified", "revoke")] == ["verified"]*2 + ["revoke"]
        path = q.STATE + "/tokens.json"
        assert json.loads(f.files[path])[-1] == f.tokens[0]
        assert any(c[0] == "mv" and c[-1] == path for c in f.commands)

    def test_single_token_install(self):
        assert q.main([]) == 0
        path = q.STATE + "/token"
        assert [(cmd, data) for cmd, data in self.fake.installs if cmd[-1] == path] == [
            (("install", "-o", "ci-qfgate", "-g", "ci-qfgate", "-m", "0600",
              "/dev/stdin", path), b"token-secret")]

    def test_install_sends_the_pinned_bytes_not_the_files_on_disk(self):
        # q132: a same-user process could swap a file between the wrapper's sha256 check and the root install.
        pinned = {rel: b"VERIFIED " + rel.encode() for rel in q.INSTALLED}
        pinned[q.DRIFT] = b"demo\n"
        self.replace(q, "_pinned", pinned)
        assert q.main([]) == 0
        got = {cmd[-1]: (cmd, data) for cmd, data in self.fake.installs}
        for rel in q.INSTALLED:
            name = rel.rsplit("/", 1)[1]
            dest = (q.SYSTEM if name in q.UNITS else q.STATE + "/") + name
            cmd, data = got[dest]
            assert cmd == ("install", "-o", "root", "-g", "root", "-m", "0644", "/dev/stdin", dest), cmd
            assert data == pinned[rel], rel
        assert not [c for c in self.fake.commands if c[0] == "install" and str(ROOT) in " ".join(map(str, c))], \
            "no install names a path in the checkout"

    def test_a_file_missing_from_the_pins_stops_before_any_root_install(self):
        pinned = {rel: b"x" for rel in q.INSTALLED if not rel.endswith("qf-merge.service")}
        pinned[q.DRIFT] = b"demo\n"
        self.replace(q, "_pinned", pinned)
        assert q.main([]) == 1
        assert "not pinned" in self.output.getvalue() or "install qf-merge.service" in self.output.getvalue()
        assert q.SYSTEM + q.UNITS[1] not in self.fake.files

    def test_repositories_reads_the_pinned_list(self):
        self.replace(q, "_pinned", {q.DRIFT: b"# comment\nalpha\nbill/beta\n"})
        assert q.repositories() == ["bill/alpha", "bill/beta"]
        self.replace(q, "_pinned", {})
        with pytest.raises(RuntimeError, match="not pinned"):
            q.repositories()

    def test_rollback_inventory_after_list_change(self):
        assert q.main([]) == 0
        (self.config / "qf-drift-repos.txt").write_text("other\n")
        assert q.main(["rollback"]) == 0
        assert not self.fake.access
        assert all(q.USER not in r["merge_whitelist_usernames"] for r in self.fake.rules.values())

    def test_rollback_continues_after_failure(self):
        f = self.fake
        assert q.main([]) == 0
        f.fail = ("PATCH", "/repos/bill/demo/branch_protections/main")
        assert q.main(["rollback"]) == 1
        assert not f.tokens and not f.access
        assert q.USER not in f.rules["/repos/"+q.CANARY+"/branch_protections/main"]["merge_whitelist_usernames"]
        assert "rollback failures" in self.output.getvalue()

    def test_apply_never_sends_approval_fields(self):
        # Manager 12-18, option 2: William's gate is protected_file_patterns + break-glass, not approvals.
        assert q.main([]) == 0
        sent = {k for method, path, body in self.fake.requests
                if method == "PATCH" and "branch_protections" in path for k in body}
        assert not any("approv" in k for k in sent)

    def test_approvals_changed_by_patch_stops_timer(self):
        # Readback must show approvals exactly as before; a Gitea that resets them is refused.
        self.fake.bad = True
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_approval_whitelist_changed_by_patch_stops_timer(self):
        self.fake.override = dict(approvals_whitelist_username=["other"])
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_merger_missing_from_readback_stops_timer(self):
        self.fake.override = dict(merge_whitelist_usernames=["other", "bill"])
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_reapply_removes_dropped_repo(self):
        config = self.config / "qf-drift-repos.txt"
        config.write_text("demo\nsecond\nthird\n")
        assert q.main([]) == 0
        config.write_text("demo\nsecond\n")
        assert q.main([]) == 0
        root = "/repos/bill/third"
        assert root + "/collaborators/" + q.USER not in self.fake.access
        assert self.fake.rules[root + "/branch_protections/main"]["merge_whitelist_usernames"] == ["other", "bill"]
        assert "removed qf-merger from bill/third" in self.output.getvalue()
        assert json.loads(self.fake.files[q.STATE + "/inventory.json"])["repos"] == ["bill/demo", "bill/second"]

    def test_non_main_not_applicable(self):
        self.fake.default = "next"
        assert q.main([]) == 0
        assert not any("/bill/demo/" in p and method not in ("GET", "PUT") for method, p, _ in self.fake.requests)
        q.main(["check"])
        out = self.output.getvalue()
        assert out.count("not applicable (default branch next)") == 2
        assert "bill/demo protection matches True" not in out

    # ---- q172: a default branch with another name (gitea-infra trunk, M2TWEOP-library master, skillforge) ----

    def trunk(self, name="trunk", **rule):
        self.fake.default = name
        path = "/repos/bill/demo/branch_protections/" + name.replace("/", "%2F")
        self.fake.rules[path] = dict(merge_whitelist_usernames=["other"], required_approvals=2,
                                     protected_file_patterns=".quality/**", enable_push=False, **rule)
        return path

    def bot_branches(self):
        return json.loads(self.fake.files[q.STATE + "/branches.json"])

    def test_other_default_branch_is_set_up_and_told_to_the_bot(self):
        f = self.fake
        for name in ("trunk", "release/v4"):
            path = self.trunk(name)
            assert q.main([]) == 0
            assert f.rules[path] == dict(merge_whitelist_usernames=["other", "bill", q.USER], required_approvals=2,
                                         protected_file_patterns=".quality/**", enable_push=False,
                                         enable_merge_whitelist=True)
            assert self.bot_branches() == {"bill/demo": name}
            assert f.rules["/repos/bill/demo/branch_protections/main"]["merge_whitelist_usernames"] == ["other"]

    def list_writes(self):
        """(mode, content) of each write of branches.json, asserting that it only ever appears by rename."""
        path = q.STATE + "/branches.json"
        assert not [a for a, _ in self.fake.installs if a[-1] == path], "written in place, not by rename"
        moves = [c for c in self.fake.commands if c[0] == "mv" and c[-1] == path]
        writes = [(a[a.index("-m") + 1], json.loads(data)) for a, data in self.fake.installs
                  if a[-1].startswith(path + ".")]
        assert len(moves) == len(writes)
        return writes

    def test_the_bot_list_is_emptied_before_the_first_change_and_published_last(self):
        f = self.fake
        assert q.main([]) == 0
        # 0644: ci-qfgate must be able to read it
        assert self.list_writes() == [("0644", {}), ("0644", {"bill/demo": "main"})]
        temp = q.STATE + "/branches.json."
        order = [a[-1] for a, _ in f.installs]
        first = next(i for i, p in enumerate(order) if p.startswith(temp))
        assert first < order.index(q.STATE + "/token") and first < order.index(q.STATE + "/qf_merge.py")

    def test_nothing_after_the_published_list_can_fail(self):
        f = self.fake
        assert q.main([]) == 0
        last = max(i for i, c in enumerate(f.commands) if c[0] == "mv" and c[-1] == q.STATE + "/branches.json")
        assert ("systemctl", "daemon-reload") in f.commands[:last]
        # What follows is the rename's own directory sync and the inventory, which holds the journal.
        after = {c[-1].partition(".json")[0] for c in f.commands[last + 1:]}
        assert after <= {q.STATE, q.STATE + "/inventory"}, after

    def test_a_rule_that_never_named_the_merger_is_not_patched(self):
        path = "/repos/bill/demo/branch_protections/main"
        for users in (None, [], ["other"]):
            self.fake.rules[path] = dict(merge_whitelist_usernames=users, protected_file_patterns="keep")
            self.trunk()
            self.fake.fail = ("PATCH", path)
            assert q.main([]) == 0, users
            assert self.fake.rules[path]["merge_whitelist_usernames"] == users
            assert self.bot_branches() == {"bill/demo": "trunk"}

    def test_a_failed_apply_leaves_a_list_that_allows_no_merge(self):
        f = self.fake
        assert q.main([]) == 0
        assert self.bot_branches() == {"bill/demo": "main"}
        for fail in (("PATCH", "/admin/users/" + q.USER),
                     ("GET", "/repos/bill/demo/branch_protections/main"),
                     ("GET", "/repos/" + q.PROBE_REPO)):
            f.files[q.STATE + "/branches.json"] = b'{"bill/demo": "main"}'
            f.fail = fail
            assert q.main([]) == 1, fail
            assert self.bot_branches() == {}, fail
            f.fail = None

    def test_main_is_told_to_the_bot_too(self):
        assert q.main([]) == 0
        assert self.bot_branches() == {"bill/demo": "main"}

    def test_other_default_branch_without_protected_files_is_left_alone(self):
        # On a governed repo William's gate is the rule's protected_file_patterns: without them the bot could merge a
        # PR that lowers .quality/tier.
        path = self.trunk()
        self.fake.rules[path]["protected_file_patterns"] = " "
        before = dict(self.fake.rules[path])
        assert q.main([]) == 0
        assert self.fake.rules[path] == before and self.bot_branches() == {}
        assert "not applicable (default branch trunk): no protected_file_patterns" in self.output.getvalue()

    def test_unprotected_other_default_branch_is_not_told_to_the_bot(self):
        self.fake.default = "trunk"
        assert q.main([]) == 0
        assert self.bot_branches() == {}
        assert "not applicable (default branch trunk): no protection rule" in self.output.getvalue()

    def test_failed_readback_on_other_branch_never_tells_the_bot(self):
        self.trunk()
        self.fake.override = dict(merge_whitelist_usernames=["other", "bill"])
        assert q.main([]) == 1
        assert self.bot_branches() == {}

    def test_readback_without_protected_files_on_other_branch_fails(self):
        for value in ("", " ", None):
            self.trunk()
            self.fake.override = dict(protected_file_patterns=value)
            assert q.main([]) == 1, value
            assert self.bot_branches() == {}
            assert "protection verification failed" in self.output.getvalue()
            self.fake.files.clear()

    def test_default_moved_to_a_branch_left_alone_cleans_the_old_one(self):
        f = self.fake
        for old_name in ("trunk", "main"):
            old = "/repos/bill/demo/branch_protections/main"
            f.default = "main"
            if old_name != "main":
                old = self.trunk(old_name)
            assert q.main([]) == 0
            assert q.USER in f.rules[old]["merge_whitelist_usernames"]
            f.default = "develop"   # no rule
            assert q.main(["check"]) == 1
            assert f"{old_name} still names {q.USER}: run apply" in self.output.getvalue()
            assert q.main([]) == 0
            assert q.USER not in f.rules[old]["merge_whitelist_usernames"]
            assert self.bot_branches() == {}
            assert json.loads(f.files[q.INVENTORY])["branches"] == {}

    def test_default_that_loses_its_protected_files_loses_the_merger_too(self):
        path = self.trunk()
        assert q.main([]) == 0
        self.fake.rules[path]["protected_file_patterns"] = ""
        assert q.main(["check"]) == 1
        assert f"trunk still names {q.USER}: run apply" in self.output.getvalue()
        assert q.main([]) == 0
        assert q.USER not in self.fake.rules[path]["merge_whitelist_usernames"]
        assert self.bot_branches() == {}

    def test_an_old_branch_that_cannot_be_cleaned_keeps_its_record(self):
        old = self.trunk()
        assert q.main([]) == 0
        self.fake.default = "develop"
        self.fake.fail = ("PATCH", old)
        assert q.main([]) == 1
        assert json.loads(self.fake.files[q.INVENTORY])["branches"] == {"bill/demo": "trunk"}

    def test_an_install_from_before_the_record_is_cleaned_on_main(self):
        f = self.fake
        assert q.main([]) == 0
        inventory = json.loads(f.files[q.INVENTORY])
        del inventory["branches"]
        f.files[q.INVENTORY] = json.dumps(inventory).encode()
        self.trunk()
        assert q.main([]) == 0
        assert q.USER not in f.rules["/repos/bill/demo/branch_protections/main"]["merge_whitelist_usernames"]
        assert self.bot_branches() == {"bill/demo": "trunk"}

    def test_rollback_takes_the_merger_out_of_the_other_branch(self):
        path = self.trunk()
        assert q.main([]) == 0
        self.fake.default = "main"   # the default moved since: rollback goes by its own record
        assert q.main(["rollback"]) == 0
        assert self.fake.rules[path]["merge_whitelist_usernames"] == ["other", "bill"]

    def test_moved_default_branch_loses_the_merger_on_the_next_apply(self):
        old = self.trunk()
        assert q.main([]) == 0
        new = self.trunk("next")
        assert q.main([]) == 0
        assert self.fake.rules[old]["merge_whitelist_usernames"] == ["other", "bill"]
        assert q.USER in self.fake.rules[new]["merge_whitelist_usernames"]
        assert self.bot_branches() == {"bill/demo": "next"}

    def test_dropped_repo_with_other_default_branch_is_cleaned(self):
        path = self.trunk()
        assert q.main([]) == 0
        (self.config / "qf-drift-repos.txt").write_text("second\n")
        self.fake.default = "main"
        assert q.main([]) == 0
        assert self.fake.rules[path]["merge_whitelist_usernames"] == ["other", "bill"]
        assert self.bot_branches() == {"bill/second": "main"}

    def test_check_flags_a_bot_list_that_lacks_the_branch(self):
        self.trunk()
        assert q.main([]) == 0
        q.main(["check"])
        assert "bot merges into" not in self.output.getvalue()
        for listed, message in (
                ({}, "bill/demo bot merges into nothing, not trunk: run apply"),
                ({"bill/demo": "main"}, "bill/demo bot merges into main, not trunk: run apply"),
                ({"bill/demo": "trunk", "bill/gone": "main"}, "bill/gone bot merges into main, not nothing: run apply")):
            self.fake.files[q.STATE + "/branches.json"] = json.dumps(listed).encode()
            assert q.main(["check"]) == 1
            assert message in self.output.getvalue()
        del self.fake.files[q.STATE + "/branches.json"]
        assert q.main(["check"]) == 1
        assert "no branches.json: run apply" in self.output.getvalue()

    def test_check_flags_a_listed_repo_that_is_no_longer_applicable(self):
        self.trunk()
        assert q.main([]) == 0
        self.fake.default = "develop"
        assert q.main(["check"]) == 1
        assert "bill/demo bot merges into trunk, not nothing: run apply" in self.output.getvalue()

    def test_second_probe_failure_records_no_pass(self):
        f = self.fake
        f.results = [(405, "Changed protected files"), (403, "protected")]
        assert q.main([]) == 0
        assert q.main(["probe"]) == 1
        assert len(f.tokens) == 1, "probe mode keeps the installed token; the timer stays off"
        assert q.STATE + "/" + q.PROOF not in f.files
        assert [x for x in f.trace if x != "create probe repo"] == ["verified", "verified", ".quality/qfmc-probe", 405, "close", "delete",
                           ".gitea/workflows/qfmc-probe.yml", 403, "close", "delete"]
        assert q.main(["enable-timer"]) == 1 and "enable" not in f.trace

    def test_ordered_probe_cleanup_before_timer(self):
        f = self.fake
        f.results = [(405, "Changed protected files"), (405, "Changed protected files")]
        assert q.main([]) == q.main(["probe"]) == q.main(["enable-timer"]) == 0
        assert [x for x in f.trace if x != "create probe repo"] == ["verified", "verified", ".quality/qfmc-probe", 405, "close", "delete",
                           ".gitea/workflows/qfmc-probe.yml", 405, "close", "delete", "enable"]

    def test_probe_runs_in_the_probe_repo_with_access_only_during_the_probe(self):
        # 12-19: qf-canary's owner has required scoped workflows (Gitea 28.4.0 applies them whatever the branch rule
        # says), so probes moved to PROBE_REPO, owner bill, Actions off; qf-merger is a collaborator only meanwhile.
        f = self.fake
        root = "/repos/" + q.PROBE_REPO
        collab = root + "/collaborators/" + q.USER
        assert q.main([]) == 0
        assert f.probe_repo == {"private": True, "has_actions": False}
        assert collab not in f.access, "no standing access after apply"
        assert q.main(["probe"]) == 0
        branches = [b for m, p, b in f.requests if m == "POST" and p == root + "/branches"]
        pulls = [b for m, p, b in f.requests if m == "POST" and p == root + "/pulls"]
        assert [b["old_branch_name"] for b in branches] == [q.PROBE_MAIN] * 2
        assert [b["base"] for b in pulls] == [q.PROBE_MAIN] * 2
        assert not any(p.startswith("/repos/" + q.CANARY + "/pulls") for _, p, _ in f.requests), "canary untouched"
        assert not any("/statuses/" in p for _, p, _ in f.requests), "no forged statuses"
        grants = [m for m, p, _ in f.requests if p == collab and m in ("PUT", "DELETE")]
        assert grants == ["PUT", "DELETE"] and collab not in f.access
        rule = f.rules[root + "/branch_protections/" + q.PROBE_MAIN]
        assert rule == {"protected_file_patterns": "keep", "enable_merge_whitelist": True,
                        "merge_whitelist_usernames": ["bill"], "enable_status_check": False,
                        "required_approvals": 0}, "qf-merger leaves the whitelist with its access"
        whitelists = [b["merge_whitelist_usernames"] for m, p, b in f.requests
                      if m == "PATCH" and p == root + "/branch_protections/" + q.PROBE_MAIN
                      and "merge_whitelist_usernames" in b]
        assert whitelists == [["bill", q.USER], ["bill"]] * 1
        assert q.main(["rollback"]) == 0
        assert f.probe_repo is None and "delete probe repo" in f.trace

    def test_a_failed_probe_still_removes_access_and_says_the_install_is_intact(self):
        f = self.fake
        f.result = (405, "Not all required status checks successful")
        assert q.main([]) == 0
        self.output.seek(0)
        self.output.truncate()
        assert q.main(["probe"]) == 1
        out = self.output.getvalue()
        assert "/repos/" + q.PROBE_REPO + "/collaborators/" + q.USER not in f.access
        assert "required scoped workflow" in out
        # 12-19: the Remaining line listed apply's steps after a probe-only failure
        assert "password changed" not in out and "remove units" not in out and "bash ~/qfmc rollback" not in out
        assert "install is intact" in out and "bash ~/qfmc probe-and-enable" in out

    def _rule_reads(self, after_delete=None, during=None):
        """Wrap api so GET of the probe repo rule returns a chosen whitelist (Gitea drops users / answers null)."""
        rule = "/repos/" + q.PROBE_REPO + "/branch_protections/" + q.PROBE_MAIN
        collab = "/repos/" + q.PROBE_REPO + "/collaborators/" + q.USER
        real, state = q.api, {"deleted": False}

        def api(auth, method, path, body=None, **kwargs):
            if method == "DELETE" and path == collab:
                state["deleted"] = True
            got = real(auth, method, path, body, **kwargs)
            if method == "GET" and path == rule and got:
                wanted = after_delete if state["deleted"] else during
                if wanted != "real":
                    got = dict(got, merge_whitelist_usernames=wanted)
            return got
        self.replace(q, "api", api)

    def test_a_grant_that_fails_half_way_is_removed(self):
        # Review 12-19: the grant ran outside the try; a whitelist readback without qf-merger left the collaborator.
        f = self.fake
        assert q.main([]) == 0
        self._rule_reads(after_delete=["bill"], during=["bill"])
        assert q.main(["probe"]) == 1
        assert "probe repo whitelist did not take" in self.output.getvalue()
        assert ("DELETE", "/repos/" + q.PROBE_REPO + "/collaborators/" + q.USER, None) in f.requests
        assert "/repos/" + q.PROBE_REPO + "/collaborators/" + q.USER not in f.access and self.merges() == 0

    def test_a_null_whitelist_after_removal_still_passes(self):
        # Review 12-19: `USER in X.get(...) or []` raised TypeError on Gitea's null whitelist and failed a clean pass.
        f = self.fake
        f.results = [(405, "Changed protected files"), (405, "Changed protected files")]
        assert q.main([]) == 0
        self._rule_reads(after_delete=None, during="real")
        assert q.main(["probe"]) == 0
        assert q.STATE + "/" + q.PROOF in f.files

    def test_probe_and_enable_is_one_session(self):
        f = self.fake
        f.results = [(405, "Changed protected files"), (405, "Changed protected files")]
        assert q.main([]) == 0
        calls = {"login": 0}
        login = q.authenticate

        def counted_login():
            calls["login"] += 1
            return login()

        with patch.object(q, "authenticate", counted_login):
            assert q.main(["probe-and-enable"]) == 0
        assert calls == {"login": 1}, "one browser sign-in for probe + enable"
        assert f.trace.count("enable") == 1

    def test_probe_and_enable_does_not_enable_after_a_failed_probe(self):
        f = self.fake
        f.result = (403, "nope")
        assert q.main([]) == 0
        assert q.main(["probe-and-enable"]) == 1
        assert "enable" not in f.trace and q.STATE + "/" + q.PROOF not in f.files

    def test_probe_retries_only_try_again_later(self):
        # Gitea 28.4.0 answers 405 "Please try again later" while a new PR's mergeability is computed.
        f = self.fake
        later = (405, "Please try again later")
        f.results = [later, later, (405, "Changed protected files"), later, (405, "Changed protected files")]
        assert q.main([]) == 0
        with patch.object(q.time, "sleep") as sleep:
            assert q.main(["probe"]) == 0
        assert [c.args for c in sleep.call_args_list if c.args == (2,)] == [(2,)] * 3

    def test_probe_gives_up_after_bounded_try_again_later(self):
        f = self.fake
        f.results = [(405, "Please try again later")] * q.MERGE_TRIES
        assert q.main([]) == 0
        with patch.object(q.time, "sleep"):
            assert q.main(["probe"]) == 1
        assert "probe inconclusive: 405 Please try again later" in self.output.getvalue()
        assert sum(1 for _, p, _ in f.requests if p.endswith("/merge")) == q.MERGE_TRIES
        assert not any("enable" in c for c in f.commands)

    def test_check_fails_when_probe_repo_patterns_drift_from_canary_main(self):
        f = self.fake
        line = f"{q.PROBE_REPO} probe repo ready (private, Actions off, canary's protected files, no standing access)"
        assert q.main([]) == 0
        q.main(["check"])   # other host checks fail in the fake; read the probe-repo verdict
        assert line + " True" in self.output.getvalue()
        f.rules["/repos/" + q.CANARY + "/branch_protections/main"]["protected_file_patterns"] = "keep;more/**"
        assert q.main(["check"]) != 0
        assert line + " False" in self.output.getvalue()

    def test_apply_refuses_canary_without_protected_files(self):
        f = self.fake
        assert q.main([]) == 0
        f.rules["/repos/" + q.CANARY + "/branch_protections/main"]["protected_file_patterns"] = ""
        assert q.main([]) == 1
        assert "canary main has no protected_file_patterns" in self.output.getvalue()

    def test_reapply_over_the_13_40_half_state(self):
        # 12-18 13:39: rollback, then an apply that installed everything and failed at the probe (required checks).
        f = self.fake
        assert q.main(["rollback"]) == 0
        f.result = (405, "Not all required status checks successful")
        assert q.main([]) == 0, "apply alone over the half state, no probe"
        assert q.main(["probe"]) == 1
        assert len(f.tokens) == 1 and not any("enable" in c for c in f.commands)
        f.result = (405, "Changed protected files")
        assert q.main(["probe"]) == 0, "a second probe over the same install"
        assert q.main(["enable-timer"]) == 0
        assert len(f.tokens) == 1, "exactly one live merger token after the retry"
        assert ("systemctl", "enable", "--now", q.UNITS[0]) in f.commands
        # rollback, then apply, over the same state: one token, and the old pass no longer counts
        assert q.main(["rollback"]) == 0 and q.main([]) == 0
        assert len(f.tokens) == 1
        assert q.main(["enable-timer"]) == 1

    def test_manual_probe_verdicts(self):
        doc = (q.HERE / "README.md").read_text()
        for phrase in ("Only HTTP 405", "protected file", "bill/qfmc-probe", "COPIED", "try again later",
                       "inconclusive", "2xx", "merged", "Write", "REQUIRED SCOPED WORKFLOWS", "probe-and-enable"):
            assert phrase in doc

    def test_rollback_detects_remaining_access(self):
        assert q.main([]) == 0
        self.fake.ignore_delete = True
        assert q.main(["rollback"]) == 1
        assert "still collaborator" in self.output.getvalue()
        assert q.STATE + "/inventory.json" in self.fake.files

    def pending_probe(self):
        self.fake.fail = ("PATCH", "/repos/" + q.PROBE_REPO + "/pulls/7")
        assert q.main([]) == 0
        assert q.main(["probe"]) == 1
        return q.STATE + "/inventory.json"

    def test_rollback_probe_cleanup_fails_then_rerun_resumes(self):
        path = self.pending_probe()
        original = self.fake.files[path]
        assert q.main(["rollback"]) == 1
        assert self.fake.files[path] == original
        assert "close probe" in self.output.getvalue()
        self.fake.fail = None
        assert q.main(["rollback"]) == 0
        assert path not in self.fake.files
        assert any(p.startswith(q.STATE + "-removed-") for p in self.fake.files)

    def test_rollback_merged_probe_without_journal_event(self):
        path = self.pending_probe()
        assert "merged PR" not in self.fake.files[path].decode()
        self.fake.fail = None
        self.fake.merged = True
        assert q.main(["rollback"]) == 1
        assert path in self.fake.files
        assert all(s in self.output.getvalue() for s in
                   (q.PROBE_REPO, "PR 7", "abc123", "revert it on " + q.PROBE_REPO + " main by hand"))

    def test_rollback_merged_probe_empty_sha_no_double_space(self):
        self.pending_probe()
        self.fake.fail = None
        orig = q.api

        def api(auth, method, path, body=None, **kwargs):
            if path.endswith("/pulls/7") and method == "GET":
                return {"merged": True, "merge_commit_sha": ""}
            return orig(auth, method, path, body, **kwargs)

        self.replace(q, "api", api)
        assert q.main(["rollback"]) == 1
        expected = f"{q.PROBE_REPO} PR 7: revert it on {q.PROBE_REPO} main by hand"
        line = next(l for l in self.output.getvalue().splitlines() if "revert it on" in l)
        assert expected in line and "  " not in line

    # agy r3 leftovers on #784 (follow-up PR, 2026-12-17).
    def test_rollback_no_inventory_but_state_left_fails(self):
        # M2: no inventory.json, but the state dir, a unit file or a token is still there.
        f = self.fake
        for leftover in (q.STATE + "/merge.log", q.SYSTEM + q.UNITS[1]):
            f.files.clear()
            f.files[leftover] = b""
            self.output.truncate(0)
            assert q.main(["rollback"]) == 1, leftover
            out = self.output.getvalue()
            assert "nothing installed" not in out
            # A leftover inside STATE is reported as the STATE dir itself.
            assert (q.STATE if leftover.startswith(q.STATE + "/") else leftover) in out
        f.files.clear()
        f.tokens.append(dict(id=98, name="qf-merge-left"))
        assert q.main(["rollback"]) == 1
        assert "nothing installed" not in self.output.getvalue()

    def test_second_rollback_checks_every_unit(self):
        # L1: after an archived rollback, every unit is verified, not just UNITS[0].
        f = self.fake
        f.files[q.STATE + "-removed-20261217"] = b""
        assert q.main(["rollback"]) == 0
        for unit in q.UNITS:
            assert ("systemctl", "is-active", "--quiet", unit) in f.commands, unit

    def test_rollback_corrupt_inventory_reports(self):
        # L2: a corrupt inventory is a reported failure (rc 1), not a traceback.
        f = self.fake
        f.files[q.INVENTORY] = b"{not json"
        assert q.main(["rollback"]) == 1
        out = self.output.getvalue()
        assert "rollback failures" in out and "Traceback" not in out

    def test_rollback_archive_syncs_parent(self):
        # L3: after mv -T STATE archive, the parent directory is synced.
        f = self.fake
        assert q.main([]) == 0
        f.commands.clear()
        assert q.main(["rollback"]) == 0
        moves = [i for i, c in enumerate(f.commands) if c[:2] == ("mv", "-T") and c[2] == q.STATE]
        assert moves
        assert ("sync", os.path.dirname(q.STATE)) in f.commands[moves[-1] + 1:]

    def test_rollback_twice_noop(self):
        f = self.fake
        assert q.main(["rollback"]) == 0
        assert "nothing installed" in self.output.getvalue()
        assert q.main([]) == q.main(["rollback"]) == 0
        f.commands.clear()
        f.requests.clear()
        assert q.main(["rollback"]) == 0
        assert ("systemctl", "is-active", "--quiet", q.UNITS[0]) in f.commands
        assert ("GET", q.TOKENS + "?limit=50&page=1", None) in f.requests
        assert all(m == "GET" or (m == "PATCH" and p == "/admin/users/" + q.USER) for m, p, _ in f.requests)
        assert not any(c[0] == "mv" or (c[0] == "rm" and c[-1] != q.STATE + "/" + q.PROOF) for c in f.commands)
        f.active_status = 0
        assert q.main(["rollback"]) == 1
        f.active_status = 3
        f.tokens.append(dict(id=99, name="qf-merge-left"))
        assert q.main(["rollback"]) == 1

    def test_inventory_before_first_mutation(self):
        original = q.sudo
        seen = []
        def inspect(*args, **kwargs):
            if args[0] == "systemctl" or "-d" in args:
                seen.append(any(p.endswith("inventory.json") and "journal" in json.loads(data)
                                for p, data in self.fake.files.items()))
            return original(*args, **kwargs)
        self.fake.files[q.SYSTEM + q.UNITS[0]] = b""
        with patch.object(q, "sudo", inspect):
            assert q.main([]) == 0
        assert seen and all(seen)

    def test_atomic_inventory_write(self):
        q.write_state("inventory.json", {"journal": []})
        commands = self.fake.commands
        [install] = [c for c in commands if c[0] == "install"]
        temp = install[-1]
        assert Path(temp).parent == Path(q.STATE)
        assert temp != q.STATE + "/inventory.json"
        assert commands[commands.index(install)+1:] == [
            ("sync", temp), ("mv", "-T", temp, q.STATE + "/inventory.json"), ("sync", q.STATE)]

    def test_apply_early_step_failures(self):
        for name in ("disable", "mkdir", "mint"):
            with self.subTest(name=name):
                self.fake.files.clear()
                self.output.seek(0)
                self.output.truncate()
                original = q.sudo
                def fail_mkdir(*args, **kwargs):
                    if args[0] == "install" and "-d" in args:
                        raise RuntimeError
                    return original(*args, **kwargs)
                change = (patch.object(q, "sudo", fail_mkdir) if name == "mkdir"
                          else patch.object(q, name, side_effect=RuntimeError))
                with change:
                    assert q.main([]) == 1
                assert all(s in self.output.getvalue() for s in
                           ("Failed:", "Completed:", "Cleanup:", "Remaining:", "bash ~/qfmc rollback"))
                [record] = [json.loads(data) for p, data in self.fake.files.items()
                            if p.endswith("inventory.json")]
                assert "journal" in record and "cleanup" in record
                assert q.main(["rollback"]) == 0

    # ---- 12-19 option (a): apply never probes or starts the timer; probe records a pass; enable-timer needs it ----

    def merges(self):
        return sum(1 for _, path, _ in self.fake.requests if path.endswith("/merge"))

    def test_apply_leaves_timer_off_and_says_probe_not_run(self):
        f = self.fake
        assert q.main([]) == 0
        assert not any("enable" in c for c in f.commands) and self.merges() == 0
        assert "probe not run, timer left off" in self.output.getvalue()
        assert "probe not run" in json.loads(f.files[q.INVENTORY])["journal"]

    def test_full_sequence_enables_once_with_a_matching_pass(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        proof = json.loads(f.files[q.STATE + "/" + q.PROOF])
        assert proof["token_id"] == f.tokens[0]["id"]
        assert proof["qf_merge_sha256"] == q.hashlib.sha256(f.files[q.STATE + "/qf_merge.py"]).hexdigest()
        assert "token-secret" not in json.dumps(proof)
        assert q.main(["enable-timer"]) == 0
        assert f.trace.count("enable") == 1

    def test_enable_timer_refuses_without_a_probe_pass(self):
        assert q.main([]) == 0
        assert q.main(["enable-timer"]) == 1
        out = self.output.getvalue()
        assert "no probe pass recorded, run probe" in out and "enable" not in self.fake.trace

    def test_enable_timer_needs_no_gitea_login(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        before = len(f.requests)
        self.replace(q, "authenticate", lambda: (_ for _ in ()).throw(AssertionError("no login")))
        assert q.main(["enable-timer"]) == 0
        assert len(f.requests) == before

    def test_reapply_invalidates_the_probe_pass(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        assert q.main([]) == 0
        assert q.STATE + "/" + q.PROOF not in f.files
        assert q.main(["enable-timer"]) == 1 and "enable" not in f.trace

    def test_pass_for_another_token_is_refused(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        path = q.STATE + "/" + q.PROOF
        f.files[path] = json.dumps(dict(json.loads(f.files[path]), token_id=999)).encode()
        assert q.main(["enable-timer"]) == 1
        assert "probe pass is for another token" in self.output.getvalue() and "enable" not in f.trace

    def test_changed_qf_merge_invalidates_the_pass(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        f.files[q.STATE + "/qf_merge.py"] = b"changed"
        assert q.main(["enable-timer"]) == 1
        assert "qf_merge.py changed since the probe" in self.output.getvalue() and "enable" not in f.trace

    def test_probe_refuses_before_any_apply(self):
        assert q.main(["probe"]) == 1
        assert "no apply recorded, run apply first" in self.output.getvalue() and self.merges() == 0

    def test_probe_refuses_an_unfinished_probe(self):
        f = self.fake
        assert q.main([]) == 0
        f.files[q.INVENTORY] = json.dumps(dict(json.loads(f.files[q.INVENTORY]), probe={"branch": "b"})).encode()
        assert q.main(["probe"]) == 1
        assert "unfinished probe, run rollback" in self.output.getvalue() and self.merges() == 0

    def test_probe_repairs_a_drifted_probe_repo_rule(self):
        f = self.fake
        assert q.main([]) == 0
        rule = "/repos/" + q.PROBE_REPO + "/branch_protections/" + q.PROBE_MAIN
        f.rules[rule]["protected_file_patterns"] = "other"
        f.results = [(405, "Changed protected files"), (405, "Changed protected files")]
        assert q.main(["probe"]) == 0, "probe repairs a drifted probe repo rule before it probes"
        assert f.rules[rule]["protected_file_patterns"] == "keep"

    def test_failed_probe_clears_an_earlier_pass(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        f.result = (405, "Not all required status checks successful")
        assert q.main(["probe"]) == 1
        assert q.STATE + "/" + q.PROOF not in f.files
        assert q.main(["enable-timer"]) == 1 and "enable" not in f.trace

    def test_check_reports_the_probe_pass(self):
        assert q.main([]) == 0
        q.main(["check"])
        assert "probe pass recorded False" in self.output.getvalue()
        assert q.main(["probe"]) == q.main(["enable-timer"]) == 0
        self.output.seek(0)
        self.output.truncate()
        q.main(["check"])
        assert "timer active True probe pass recorded True" in self.output.getvalue()

    def test_probe_mode_failure_at_each_step(self):
        canary = "/repos/" + q.PROBE_REPO
        for step, method, target in [
            ("read inventory", "test", q.INVENTORY),
            ("clear old probe pass", "rm", q.STATE + "/" + q.PROOF),
            ("read token", "cat", q.STATE + "/token"),
            ("verify token", "GET", "/user"),
            ("probe branch", "POST", canary + "/branches"),
            ("probe file", "POST", canary + "/contents/.quality/qfmc-probe"),
            ("probe pull", "POST", canary + "/pulls"),
            ("probe merge", "POST", canary + "/pulls/7/merge"),
            ("probe close", "PATCH", canary + "/pulls/7"),
            ("record probe pass", "mv", q.STATE + "/" + q.PROOF),
        ]:
            with self.subTest(step=step):
                self.setUp()
                f = self.fake
                assert q.main([]) == 0
                self.output.seek(0)
                self.output.truncate()
                original = q.sudo if method.islower() else q.api

                def inject(*args, **kwargs):
                    if (method, target) == args[1:3] or (args[0] == method and target in args):
                        raise RuntimeError("injected admin-secret token-secret")
                    return original(*args, **kwargs)

                with patch.object(q, "sudo" if method.islower() else "api", inject):
                    assert q.main(["probe"]) == 1
                out = self.output.getvalue()
                assert "Failed: " + step in out and "secret" not in out
                assert ("timer unchanged" if step == "read inventory" else "timer left off") in out
                assert "enable" not in f.trace and q.STATE + "/" + q.PROOF not in f.files
                assert len(f.tokens) == 1, "probe mode never revokes the installed token"

    # ---- review 12-19 ----

    def test_probe_refuses_a_token_other_than_the_latest_apply(self):
        # apply minted token 2 but failed before installing it: /token still holds token 1, which must not pass.
        f = self.fake
        assert q.main([]) == 0
        f.files[q.INVENTORY] = json.dumps(dict(json.loads(f.files[q.INVENTORY]),
                                               latest_token={"name": "qf-merge-new", "id": 2})).encode()
        assert q.main(["probe"]) == 1
        assert "installed token is not the latest apply's, run apply" in self.output.getvalue()
        assert self.merges() == 0 and q.STATE + "/" + q.PROOF not in f.files

    def test_token_id_is_recorded_after_the_token(self):
        f = self.fake
        assert q.main([]) == 0
        installs = [c for c in f.commands if c[0] in ("install", "mv")]
        token_at = installs.index(next(c for c in installs if c[-1] == q.STATE + "/token"))
        marker_at = installs.index(next(c for c in installs if c[-1] == q.STATE + "/" + q.TOKEN_ID))
        assert token_at < marker_at
        assert json.loads(f.files[q.STATE + "/" + q.TOKEN_ID]) == f.tokens[0]["id"]

    def test_half_failed_rollback_leaves_no_pass(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        f.active_status = 0   # the units will not stop: rollback fails before archiving
        assert q.main(["rollback"]) == 1
        assert q.STATE + "/" + q.PROOF not in f.files
        f.active_status = 3
        assert q.main(["enable-timer"]) == 1 and "enable" not in f.trace

    def test_failed_check_after_enable_turns_the_timer_off(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        self.replace(q, "check_host", lambda: False)
        assert q.main(["enable-timer"]) == 1
        out = self.output.getvalue()
        assert "timer or token check failed after enable" in out and "timer left off" in out and not f.timer_on

    def test_probe_events_join_the_persisted_journal(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        journal = json.loads(f.files[q.INVENTORY])["journal"]
        assert "user created" in journal or "password rotated" in journal
        assert "probe passed" in journal and any(e.startswith("closed PR ") for e in journal)

    def test_enable_timer_failure_turns_the_timer_off(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == 0
        original = q.sudo

        def inject(*args, **kwargs):
            if args[:2] == ("systemctl", "enable"):
                f.timer_on = True
                raise RuntimeError("injected")
            return original(*args, **kwargs)

        with patch.object(q, "sudo", inject):
            assert q.main(["enable-timer"]) == 1
        out = self.output.getvalue()
        assert "Failed: enable timer" in out and "timer left off" in out and not f.timer_on

    def test_failed_verification_preserves_old_token(self):
        f = self.fake
        assert q.main([]) == q.main(["probe"]) == q.main(["enable-timer"]) == 0
        f.fail = ("GET", "/user")
        assert q.main([]) == 1
        assert [t["id"] for t in f.tokens] == [1]
        assert f.trace.count("enable") == 1

    def test_rollback_revokes_inventory_token_if_renamed(self):
        assert q.main([]) == 0
        self.fake.tokens[0]["name"] = "renamed"
        assert q.main(["rollback"]) == 0
        assert not self.fake.tokens

    def test_missing_main_rule_never_matches(self):
        self.fake.missing_rule = True
        assert q.main(["check"]) == 1
        assert "bill/demo protection matches False" in self.output.getvalue()

    def test_rollback_uses_records_when_listing_fails(self):
        assert q.main([]) == 0
        self.fake.fail = ("GET", q.TOKENS + "?limit=50&page=1")
        assert q.main(["rollback"]) == 1
        assert not self.fake.tokens

    def test_apply_preflight_failure_summary(self):
        for name, step in [("authenticate", "authenticate"), ("repositories", "read repositories")]:
            with self.subTest(step=step), patch.object(q, name, side_effect=RuntimeError("admin-secret")):
                self.output.seek(0)
                self.output.truncate()
                assert q.main([]) == 1
                out = self.output.getvalue()
                assert f"Failed: {step} RuntimeError" in out
                assert "Completed: none" in out and "Cleanup: timer unchanged" in out
                assert "Remaining:" in out and "bash ~/qfmc rollback" in out
                assert "secret" not in out and not self.fake.commands

    def test_partial_apply_rollback_retries_probe_and_token(self):
        f = self.fake
        f.existing = False
        original = q.api

        def fail_cleanup(auth, method, path, *args, **kwargs):
            if method == "DELETE":
                raise RuntimeError("token-secret")
            return original(auth, method, path, *args, **kwargs)

        assert q.main([]) == 0
        with patch.object(q, "api", fail_cleanup):
            assert q.main(["probe"]) == 1
        out = self.output.getvalue()
        assert "unfinished probe in " + q.PROBE_REPO in out
        assert "secret" not in out
        inventory = json.loads(f.files[q.STATE + "/inventory.json"])
        assert "user created" in inventory["journal"]
        branch = inventory["probe"]["branch"]
        assert q.main(["rollback"]) == 0
        assert ("DELETE", "/repos/" + q.PROBE_REPO + "/branches/" + branch, None) in f.requests
        assert not f.tokens and not f.access

    def test_apply_failure_summary(self):
        root = "/repos/bill/demo"
        canary = "/repos/" + q.CANARY
        for step, method, target in [
            ("verify account", "GET", "/users/" + q.USER),
            ("disable", "systemctl", "disable"),
            ("state", "install", q.STATE),
            ("read token records", "test", q.STATE + "/tokens.json"),
            ("read inventory", "test", q.STATE + "/inventory.json"),
            ("create user", "POST", "/admin/users"),
            ("rotate password", "PATCH", "/admin/users/" + q.USER),
            ("mint token", "POST", q.TOKENS),
            ("token records", "mv", q.STATE + "/tokens.json"),
            ("inventory", "mv", q.STATE + "/inventory.json"),
            ("install token", "install", q.STATE + "/token"),
            ("install qf_merge.py", "install", q.STATE + "/qf_merge.py"),
            ("install regent.py", "install", q.STATE + "/regent.py"),
            ("install qf-drift-repos.txt", "install", q.STATE + "/qf-drift-repos.txt"),
            ("install qf-gate-contexts.txt", "install", q.STATE + "/qf-gate-contexts.txt"),
            ("install qf-merge.timer", "install", q.SYSTEM + q.UNITS[0]),
            ("install qf-merge.service", "install", q.SYSTEM + q.UNITS[1]),
            ("verify token", "GET", "/user"),
            ("list old tokens", "GET", q.TOKENS + "?limit=50&page=1"),
            ("revoke old token", "DELETE", q.TOKENS + "/0"),
            ("remove protection membership", "PATCH", "/repos/bill/old/branch_protections/main"),
            ("remove collaborator", "DELETE", "/repos/bill/old/collaborators/" + q.USER),
            ("collaborator bill/demo", "PUT", root + "/collaborators/" + q.USER),
            ("protection bill/demo", "PATCH", root + "/branch_protections/main"),
            ("collaborator " + q.CANARY, "PUT", canary + "/collaborators/" + q.USER),
            ("verify collaborator", "GET", canary + "/collaborators/" + q.USER + "/permission"),
            ("protection " + q.CANARY, "PATCH", canary + "/branch_protections/main"),
            ("reload", "systemctl", "daemon-reload"),
        ]:
            with self.subTest(step=step, target=target):
                f = self.fake
                f.files = {q.SYSTEM + q.UNITS[0]: b""}
                f.rules.clear()
                f.tokens.clear()
                if step == "revoke old token":
                    f.tokens.append({"id": 0, "name": "qf-merge-old"})
                if step.startswith("remove "):
                    f.files[q.STATE + "/inventory.json"] = json.dumps(
                        dict(repos=["bill/old"], canary=q.CANARY, tokens=[])).encode()
                    f.rules["/repos/bill/old/branch_protections/main"] = dict(merge_whitelist_usernames=[q.USER])
                f.existing = step != "create user"
                self.output.seek(0)
                self.output.truncate()
                original = q.sudo if method.islower() else q.api
                def inject(*args, **kwargs):
                    if ((method, target) == args[1:3]
                            or (args[0] == method and target in args
                                and not (step == "inventory" and q.PENDING in args))):
                        raise RuntimeError("injected admin-secret password-secret token-secret")
                    return original(*args, **kwargs)

                with patch.object(q, "sudo" if method.islower() else "api", inject):
                    assert q.main([]) == 1
                out = self.output.getvalue()
                assert "Failed: " + step in out and "RuntimeError" in out
                assert all(s in out for s in ("Completed:", "Cleanup:", "Remaining:", "bash ~/qfmc rollback"))
                inventory = f.files.get(q.STATE + "/inventory.json", b"")
                assert "secret" not in out + repr(inventory)
                assert [t["id"] for t in f.tokens] == ([0] if step == "revoke old token" else [])
                if step == "reload":
                    journal = json.loads(inventory)["journal"]
                    assert journal.index("password rotated") < journal.index("token minted")
                    assert "token revoked" in out and "timer left off" in out

    def run_with_oauth(self, argv, token="bill-oauth-secret", verify=None, error=None):
        """main() with the real authenticate() and a fake oauth_login module in its place (the browser is the fake)."""
        logins = []

        def login(url, cid, out=print, **kwargs):
            assert self.dumpable_off, "dumpable is turned off before the sign-in"
            logins.append((url, cid))
            out("Sign in to Gitea in your browser (use your security key) and approve qf-cli:\n  "
                + url + "/login/oauth/authorize?state=s")
            if error:
                raise error
            return token

        fake = SimpleNamespace(login=login, bearer=lambda t: "Bearer " + t,
                               parse_client_id=lambda text: text.strip())
        with (patch.object(q, "authenticate", self.real_authenticate),
              patch.object(q, "verify_admin", verify or self.real_verify_admin),
              patch.dict(q._oauth, {"module": fake, "client_id": "cid-1"})):
            rc = q.main(argv)
        return rc, logins

    def test_oauth_apply_happy_path(self):
        f = self.fake
        rc, logins = self.run_with_oauth(["apply"])
        assert rc == 0
        assert logins == [(q.URL, "cid-1")], "one browser sign-in per run"
        assert not getattr(f, "bill_tokens_touched", False), "no bill session token is minted or deleted"
        assert all(a == "Bearer bill-oauth-secret" for a, _, p, _, _ in f.auth_requests
                   if not p.startswith(q.TOKENS) and a.split(" ", 1)[1] != "token-secret")
        assert self.dumpable_off, "dumpable off before the sign-in"
        out = self.output.getvalue()
        assert "bill-oauth-secret" not in out and "session token" not in out
        merger_calls = [(a, m, p) for a, m, p, _, _ in f.auth_requests if p.startswith(q.TOKENS)]
        assert merger_calls
        for a, _, _ in merger_calls:
            assert a.startswith("Basic ")
            user = base64.b64decode(a[6:]).decode().split(":", 1)[0]
            assert user == q.USER

    def test_oauth_rollback_with_existing_merger_rotates_and_revokes(self):
        f = self.fake
        assert q.main([]) == 0
        f.auth_requests.clear()
        rc, _ = self.run_with_oauth(["rollback"])
        assert rc == 0
        assert not f.tokens
        patches = [(a, p) for a, m, p, _, _ in f.auth_requests
                   if m == "PATCH" and p == "/admin/users/" + q.USER]
        assert len(patches) == 1 and patches[0][0] == "Bearer bill-oauth-secret"
        merger_calls = [(a, m, p) for a, m, p, _, _ in f.auth_requests if p.startswith(q.TOKENS)]
        assert merger_calls and all(a.startswith("Basic ") for a, _, _ in merger_calls)
        assert "rotate password" in self.output.getvalue()
        assert "password-secret" not in self.output.getvalue()

    def test_oauth_rollback_with_no_merger_account(self):
        f = self.fake
        f.existing = False
        rc, _ = self.run_with_oauth(["rollback"])
        assert rc == 0
        assert "nothing installed" in self.output.getvalue()
        assert not any(p == "/admin/users/" + q.USER for _, _, p, _, _ in f.auth_requests)
        assert not any(p.startswith(q.TOKENS) for _, _, p, _, _ in f.auth_requests)

    def test_oauth_no_sign_in_fails_cleanly_nothing_changed(self):
        f = self.fake

        class LoginError(RuntimeError):
            pass

        rc, _ = self.run_with_oauth(["apply"], error=LoginError("no sign-in within 5 minutes"))
        assert rc == 1
        assert "Failed: authenticate" in self.output.getvalue()
        assert not f.commands and not f.files and not f.requests

    def test_oauth_not_admin_stops_before_any_change(self):
        f = self.fake

        def not_admin(session):
            raise RuntimeError

        rc, _ = self.run_with_oauth(["apply"], verify=not_admin)
        assert rc == 1
        assert not f.commands and not f.files

    def test_authenticate_refuses_without_the_pinned_module(self):
        with (patch.object(q, "authenticate", self.real_authenticate), patch.dict(q._oauth, clear=True)):
            with pytest.raises(RuntimeError, match="not loaded"):
                q.authenticate()

    def test_use_pinned_compiles_oauth_login_from_the_given_bytes_only(self):
        root = Path(__file__).resolve().parents[1]
        pinned = {q.OAUTH: (root / q.OAUTH).read_bytes() + b"\nMARK = 'from pinned bytes'\n",
                  # not the id on disk: a read of config/qf-oauth-client.txt would fail this test
                  q.CLIENT: b"# comment\n00000000-1111-2222-3333-444444444444\n"}
        with patch.dict(q._oauth, clear=True):
            module = q.use_pinned(pinned, root)
            assert module.MARK == "from pinned bytes"
            assert q._oauth["client_id"] == "00000000-1111-2222-3333-444444444444"
        for missing in (q.OAUTH, q.CLIENT):
            with patch.dict(q._oauth, clear=True), pytest.raises(RuntimeError, match="not pinned"):
                q.use_pinned({k: v for k, v in pinned.items() if k != missing}, root)

    def test_sudo_is_called_by_absolute_path(self):
        # q131: ~/.local/bin is first on Debian's PATH; a fake sudo there must never run.
        seen = []
        with patch.object(q.subprocess, "run", lambda argv, **kw: seen.append(argv)):
            REAL_SUDO("true")
        assert seen == [["/usr/bin/sudo", "true"]]

    def test_running_qfmc_py_directly_is_refused(self):
        import subprocess
        import sys
        out = subprocess.run([sys.executable, "-I", str(Path(q.__file__))], capture_output=True, text=True)
        assert out.returncode != 0 and "pinned wrapper" in out.stderr

    def test_oauth_token_never_leaks_to_stdout_state_or_journal(self):
        f = self.fake
        rc, _ = self.run_with_oauth(["apply"])
        assert rc == 0
        out = self.output.getvalue()
        state_dump = repr(f.files)
        assert "bill-oauth-secret" not in out + state_dump
        assert not q._secrets, "main() forgets every secret at the end"

    def test_apply_needs_every_scope_it_uses(self):
        # The fake enforces scopes; a token missing any one of them fails apply with 403 (12-18 12:34).
        f = self.fake
        for missing_scope in ("read:user", "write:admin", "write:repository"):
            f.files.clear()
            f.session_tokens["limited"] = {
                "user": "bill", "is_admin": True,
                "scopes": [s for s in ("write:admin", "write:repository", "read:user") if s != missing_scope],
            }
            with patch.object(q, "authenticate", lambda: q.Session("token limited")):
                assert q.main(["apply"]) == 1
            assert "403" in self.output.getvalue()

    def test_api_otp_header(self):
        seen_headers = []

        class FakeResp:
            status = 200
            def read(self):
                return b'{"ok": true}'
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        class FakeOpener:
            def open(self, req, timeout=20):
                seen_headers.append(dict(req.header_items()))
                return FakeResp()

        with patch.object(q.urllib.request, "build_opener", return_value=FakeOpener()):
            REAL_API("Basic abc", "POST", "/users/bill/tokens", {"name": "x"}, otp="123456")
            REAL_API("Basic abc", "GET", "/user")
        assert seen_headers[0]["X-gitea-otp"] == "123456"
        assert "X-gitea-otp" not in seen_headers[1]
