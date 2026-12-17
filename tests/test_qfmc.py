from types import SimpleNamespace

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.qf_merge import qfmc as q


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
        self.enterContext(contextlib.redirect_stderr(self.output))
        self.replace(q, "CONFIG", tmp_path)
        (tmp_path / "qf-drift-repos.txt").write_text("demo\n")
        self.replace(q.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="bill"))
        self.replace(q, "authenticate", lambda: "admin-secret")
        self.replace(q.secrets, "token_urlsafe", lambda n: "password-secret")
        f = SimpleNamespace(commands=[], requests=[], merged=False, tokens=[], files={}, trace=[], results=[], installs=[], default="main", bad=False, fail=None, serial=0)
        f.result = (405, "Protected file")
        f.rules = {}
        f.access = {}
        f.override = {}
        f.existing = True

        def sudo(*args, **kwargs):
            f.commands.append(args)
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
                return SimpleNamespace(returncode=3)
            if args[0] == "test":
                return SimpleNamespace(returncode=int(args[-1] not in f.files))
            if args[0] == "rm":
                for path in args[2:]:
                    f.files.pop(path, None)
            if "enable" in args:
                f.trace.append("enable")
            if args[-1] == q.STATE + "/token" and args[0] == "install":
                assert kwargs["data"] == b"token-secret"
            return SimpleNamespace(returncode=0, stdout=b"")

        def api(auth, method, path, body=None, **kwargs):
            f.requests.append((method, path, body))
            if (method, path) == f.fail:
                raise RuntimeError
            if path == "/user":
                assert auth == "token token-secret"
                f.trace.append("verified")
                return {"login": q.USER}
            if path.startswith("/repos/bill/") and path.count("/") == 3:
                return {"default_branch": f.default}
            if path.startswith(q.TOKENS + "/"):
                f.trace.append("revoke")
                f.tokens.remove(next(t for t in f.tokens if str(t["id"]) == path.split("/")[-1]))
                return True
            if path.split("?")[0] == q.TOKENS:
                if method == "POST":
                    f.serial += 1
                    f.tokens.append(dict(id=f.serial, name=body["name"]))
                    return dict(f.tokens[-1], sha1="token-secret")
                return [] if "page=" in path and not path.endswith("page=1") else f.tokens.copy()
            if "/contents/" in path and method == "POST":
                f.trace.append(path.split("/contents/")[1])
            if body == {"state": "closed"}:
                f.trace.append("close")
            if "/branches/" in path and method == "DELETE":
                f.trace.append("delete")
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
                    if not getattr(f, "ignore_delete", False):
                        f.access.pop(path, None)
                return f.access.get(path.removesuffix("/permission"))
            if "tier?" in path:
                return None
            if path.endswith("/pulls"):
                return dict(number=7, head={"sha": "checked"})
            if path.endswith("/merge"):
                assert auth == "token token-secret" and body["head_commit_id"] == "checked"
                result = f.results.pop(0) if f.results else f.result
                f.trace.append(result[0])
                return result
            if path.endswith("/pulls/7") and method == "GET":
                return {"merged": f.merged}
            if path == "/users/" + q.USER:
                return {"is_admin": False} if f.existing else None
            return True

        self.replace(q, "sudo", sudo)
        self.replace(q, "api", api)
        self.fake = f

    def test_protection_patch_only_named_fields(self):
        fake = self.fake
        assert q.main([]) == 0
        patches = [body for method, path, body in fake.requests
                   if method == "PATCH" and "branch_protections" in path]
        assert patches == [dict(enable_merge_whitelist=True, merge_whitelist_usernames=["other", "bill", q.USER],
                                approvals_whitelist_usernames=["bill"],
                                enable_approvals_whitelist=True),
                           dict(merge_whitelist_usernames=["other", q.USER])]
        assert sum(path.endswith("/merge") for _, path, _ in fake.requests) == 2
        assert ("systemctl", "enable", "--now", q.UNITS[0]) in fake.commands

    def test_probe_merge_success_exit_1_timer_not_enabled(self):
        fake = self.fake
        fake.result = (204, "")
        assert q.main(["apply"]) == 1
        assert "PROTECTED-FILE PROBE MERGED: do not enable" in self.output.getvalue()
        assert not any("enable" in cmd for cmd in fake.commands)
        assert any(method == "DELETE" and "/branches/" in path for method, path, _ in fake.requests)
        assert any(body == {"state": "closed"} for _, _, body in fake.requests)

    def test_inconclusive(self):
        for status, message in [(405, "missing statuses"), (403, "protected")]:
            self.fake.result = (status, message)
            assert q.main([]) == 1
            assert f"probe inconclusive: {status} {message}" in self.output.getvalue()
            assert not any("enable" in cmd for cmd in self.fake.commands)

    def test_merged_on_readback(self):
        self.fake.merged = True
        assert q.main([]) == 1
        assert "PROTECTED-FILE PROBE MERGED" in self.output.getvalue()
        assert not any("enable" in cmd for cmd in self.fake.commands)
        assert not any(body == {"state": "closed"} for _, _, body in self.fake.requests)
        assert any(m == "DELETE" and "/branches/" in p for m, p, _ in self.fake.requests)

    def test_canary_access_and_rollback(self):
        f = self.fake
        f.result = (409, "PROTECT")
        root = "/repos/" + q.CANARY
        path = root + "/collaborators/" + q.USER
        rule = root + "/branch_protections/main"
        assert q.main([]) == 0
        assert f.access[path] == {"permission": "write"}
        assert f.rules[rule]["merge_whitelist_usernames"] == ["other", q.USER]
        before = f.requests[:next(i for i, (_, p, _) in enumerate(f.requests)
                                  if p.endswith("/merge"))]
        assert ("GET", path + "/permission", None) in before
        assert before.count(("GET", rule, None)) == 2
        assert q.main(["rollback"]) == 0
        assert path not in f.access
        assert f.rules[rule]["merge_whitelist_usernames"] == ["other"]

    def test_rollback_archives_state_with_merge_log(self):
        fake = self.fake
        assert q.main([]) == 0
        fake.files[q.STATE + "/merge.log"] = b"history"
        assert q.main(["rollback"]) == 0
        [move] = [cmd for cmd in fake.commands if cmd[0] == "mv"]
        assert move[-2] == q.STATE
        self.assertRegex(move[-1], q.STATE + r"-removed-\d{20}$")
        assert fake.files[move[-1] + "/merge.log"] == b"history"
        assert q.STATE not in fake.files
        assert not any(c[0] == "rm" and c[-1].startswith(q.STATE + "/") for c in fake.commands)
        assert ("DELETE", q.TOKENS + "/1", None) in fake.requests

    def test_no_secret_in_output(self):
        fake = self.fake
        assert q.main(["apply"]) == 0
        output = self.output.getvalue()
        assert "secret" not in output + repr(fake.commands)

    def test_inconclusive_scrubs_all_secrets(self):
        self.fake.result = (403, "token-secret password-secret admin-secret")
        assert q.main([]) == 1
        assert "probe inconclusive" in self.output.getvalue()
        assert "secret" not in self.output.getvalue()

    def test_second_apply_one_token(self):
        f = self.fake
        assert q.main([]) == q.main([]) == 0
        assert len(f.tokens) == 1 and f.tokens[0]["id"] == 2
        assert f.trace[-1] == "enable"
        assert [x for x in f.trace if x in ("verified", "revoke")] == ["verified"]*2 + ["revoke"]
        path = q.STATE + "/tokens.json"
        assert json.loads(f.files[path])[-1] == f.tokens[0]
        assert ("install", "-o", "root", "-g", "root", "-m", "0600", "/dev/stdin", path) in f.commands

    def test_single_token_install(self):
        assert q.main([]) == 0
        path = q.STATE + "/token"
        assert [(cmd, data) for cmd, data in self.fake.installs if cmd[-1] == path] == [
            (("install", "-o", "ci-qfgate", "-g", "ci-qfgate", "-m", "0600",
              "/dev/stdin", path), b"token-secret")]

    def test_rollback_inventory_after_list_change(self):
        assert q.main([]) == 0
        (q.CONFIG / "qf-drift-repos.txt").write_text("other\n")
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

    def test_ignored_approval_patch_stops_timer(self):
        self.fake.bad = True
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_extra_approver_rejected(self):
        self.fake.override = dict(approvals_whitelist_usernames=["bill", "other"])
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_lower_approval_count_rejected(self):
        self.fake.override = dict(required_approvals=1)
        assert q.main([]) == 1
        assert "enable" not in self.fake.trace

    def test_reapply_removes_dropped_repo(self):
        config = q.CONFIG / "qf-drift-repos.txt"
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
        assert not any("/bill/demo/" in p for p in self.fake.rules)
        q.main(["check"])
        out = self.output.getvalue()
        assert out.count("not applicable (default branch next)") == 2
        assert "bill/demo protection matches True" not in out

    def test_second_probe_failure_revokes(self):
        f = self.fake
        f.results = [(405, "protected"), (403, "protected")]
        assert q.main([]) == 1
        assert not f.tokens and "revoked" in self.output.getvalue()
        assert f.trace == ["verified", ".quality/qfmc-probe", 405, "close", "delete",
                           ".gitea/workflows/qfmc-probe.yml", 403, "close", "delete", "revoke"]

    def test_ordered_probe_cleanup_before_timer(self):
        f = self.fake
        f.results = [(409, "protected"), (405, "protected")]
        assert q.main([]) == 0
        assert f.trace == ["verified", ".quality/qfmc-probe", 409, "close", "delete",
                           ".gitea/workflows/qfmc-probe.yml", 405, "close", "delete", "enable"]

    def test_manual_probe_verdicts(self):
        doc = (q.HERE / "README.md").read_text()
        for phrase in ("405 or 409", "protect", "inconclusive", "2xx", "merged", "Write"):
            assert phrase in doc

    def test_rollback_detects_remaining_access(self):
        assert q.main([]) == 0
        self.fake.ignore_delete = True
        assert q.main(["rollback"]) == 1
        assert "still collaborator" in self.output.getvalue()

    def test_failed_verification_preserves_old_token(self):
        f = self.fake
        assert q.main([]) == 0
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

        with patch.object(q, "api", fail_cleanup):
            assert q.main([]) == 1
        out = self.output.getvalue()
        assert "token revocation failed" in out and "unfinished canary probe" in out
        assert "secret" not in out
        inventory = json.loads(f.files[q.STATE + "/inventory.json"])
        assert "user created" in inventory["journal"]
        branch = inventory["probe"]["branch"]
        assert q.main(["rollback"]) == 0
        assert ("DELETE", "/repos/" + q.CANARY + "/branches/" + branch, None) in f.requests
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
            ("token records", "install", q.STATE + "/tokens.json"),
            ("inventory", "install", q.STATE + "/inventory.json"),
            ("install token", "install", q.STATE + "/token"),
            ("install qf_merge.py", "install", q.STATE + "/qf_merge.py"),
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
            ("probe", "POST", canary + "/branches"),
            ("probe file", "POST", canary + "/contents/.quality/qfmc-probe"),
            ("probe", "POST", canary + "/pulls"),
            ("probe", "POST", canary + "/pulls/7/merge"),
            ("probe close", "PATCH", canary + "/pulls/7"),
            ("reload", "systemctl", "daemon-reload"),
            ("enable timer", "systemctl", "enable"),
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
                    if (method, target) == args[1:3] or (args[0] == method and target in args):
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
                if step == "enable timer":
                    journal = json.loads(inventory)["journal"]
                    assert journal.index("password rotated") < journal.index("token minted")
                    assert "token revoked" in out and "timer left off" in out
