import base64
import json
import datetime
import fcntl
import os
from types import SimpleNamespace

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.qf_merge import qf_merge as m

SHA = "a" * 40
SECRET = "fake-test-credential"
REPO = "bill/demo"


def review(sha=SHA, state="APPROVED", number=1):
    return dict(id=number, user={"login": "bill"}, commit_id=sha, state=state)


class TransportTests(unittest.TestCase):
    def test_authorization_header_only_no_redirect(self):
        with patch.object(m.urllib.request, "build_opener") as build:
            response = build.return_value.open.return_value
            response.code = 204
            response.read.return_value = b""
            m.http(SECRET, "POST", "/repos/bill/demo/pulls/1/merge", {"Do": "merge"})
            call = build.return_value.open.call_args
            request = call.args[0]
            headers = dict(request.header_items())
            assert headers.pop("Authorization") == "token " + SECRET
            assert SECRET not in repr((request.full_url, request.data, headers))
            assert call.kwargs["timeout"] == 20
            assert build.call_args.args[0]().redirect_request() is None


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
        self.replace(m, "STATE", tmp_path)
        for key in ("TOKEN", "REPOS", "CONTEXTS"):
            self.replace(m, key, tmp_path / key)
        m.TOKEN.write_text(SECRET)
        m.TOKEN.chmod(0o600)
        m.REPOS.write_text("demo # comment\n")
        m.CONTEXTS.write_text(REPO + "\tGate / *\n")
        pr = dict(number=1, title="change", mergeable=True, base={"ref": "main"},
                  head={"sha": SHA, "repo": {"full_name": REPO}})
        f = SimpleNamespace(pr=pr, pulls=[pr], default="main", level="tool", posts=[],
                            statuses=[dict(id=1, context="Gate / test", status="success")],
                            protection={"enable_status_check": False, "status_check_contexts": []},
                            reviews=[], code=204, calls=[])

        def http(token, method, path, body=None):
            assert token == SECRET and SECRET not in path
            f.calls.append(path)
            if method == "POST":
                assert path.endswith("/merge")
                f.posts.append(body)
                return f.code, {"message": "protected " + SECRET}
            # qf-merger is write-only: Gitea answers 403 on /branch_protections (admin), so it must never be asked.
            assert "/branch_protections" not in path
            repo = "/".join(path.split("/")[2:4])
            assert repo == REPO or repo in f.repos
            if path.endswith("/branches/main"):
                return 200, {"name": "main", "protected": f.protection is not None, **(f.protection or {})}
            if path.endswith("?ref=main"):
                assert path.endswith("/contents/.quality/tier?ref=main")
                if not f.level:
                    return 404, {}
                return 200, {"content": base64.b64encode(("# tier\n" + f.level).encode())}
            if "/pulls?" in path:
                pulls = f.pulls if repo == REPO else f.repos[repo]
                return 200, pulls if path.endswith("page=1") else []
            if "/status?" in path:
                assert path.partition("?")[0] == f"/repos/{repo}/commits/{f.pr['head']['sha']}/status"
                start = (int(path.split("page=")[1]) - 1) * 30
                return 200, {"statuses": f.statuses[start:start+30],
                             "total_count": getattr(f, "total", len(f.statuses))}
            if "/reviews?" in path:
                return 200, f.reviews if path.endswith("page=1") else []
            assert path == "/repos/" + repo
            return 200, {"default_branch": f.default}

        f.repos = {}
        self.replace(m, "http", http)
        self.fake = f

    def assert_bad_token(self, bad):
        fake = self.fake
        if bad == "mode":
            m.TOKEN.chmod(0o640)
        elif bad == "owner":
            uid = os.getuid()
            self.replace(os, "getuid", lambda: uid + 1)
        else:
            m.TOKEN.symlink_to(m.TOKEN.rename(m.STATE / "real"))
        assert m.main() == 2 and not fake.calls
    def assert_skip(self, case):
        fake = self.fake
        fake.pr.update({
            "non_main_base": dict(base={"ref": "next"}),
            "fork": dict(head={"sha": SHA, "repo": {"full_name": "other/demo"}}),
            "draft": dict(draft=True), "WIP": dict(title="WIP: fix"),
            "bracket_WIP": dict(title="[WIP] fix"), "hold_label": dict(labels=[{"name": "HOLD"}]),
            "hold_title": dict(title="[Hold] change"), "unmergeable": dict(mergeable=False),
        }[case])
        assert m.main() == 0 and not fake.posts
    def assert_limit(self, code):
        fake = self.fake
        fake.pulls = [dict(fake.pr, number=i) for i in range(1, 6)]
        fake.code = code
        assert m.main() == 0 and len(fake.posts) == 3
        output = self.output.getvalue()
        assert output == (m.STATE / "merge.log").read_text()
        assert SECRET not in output
        result = f"refused {code} protected [redacted]"
        assert len(output.splitlines()) == 5
        for number, line in enumerate(output.splitlines(), 1):
            stamp = line.split()[0]
            assert datetime.datetime.fromisoformat(stamp).utcoffset() == datetime.timedelta()
            expected = result if number <= 3 else "skip merge limit reached"
            assert line == f"{stamp} {REPO}#{number} {SHA[:12]} tool {expected}"
    def test_stop_before_token_read(self):
        fake = self.fake
        (m.STATE / "STOP").touch()
        self.replace(m, "read_token", lambda: self.fail("token read"))
        assert m.main() == 0 and not fake.calls

    def test_bad_token_exits_2_mode(self):
        self.assert_bad_token("mode")


    def test_bad_token_exits_2_owner(self):
        self.assert_bad_token("owner")


    def test_bad_token_exits_2_symlink(self):
        self.assert_bad_token("symlink")


    def test_lock_held_exits_0(self):
        fake = self.fake
        with (m.STATE / "lock").open("w") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            assert m.main() == 0 and not fake.calls

    def test_skip_non_main_base(self):
        self.assert_skip("non_main_base")


    def test_skip_fork(self):
        self.assert_skip("fork")


    def test_skip_draft(self):
        self.assert_skip("draft")


    def test_skip_WIP(self):
        self.assert_skip("WIP")


    def test_skip_bracket_WIP(self):
        self.assert_skip("bracket_WIP")


    def test_skip_hold_label(self):
        self.assert_skip("hold_label")


    def test_skip_hold_title(self):
        self.assert_skip("hold_title")


    def test_skip_unmergeable(self):
        self.assert_skip("unmergeable")

    def test_any_hold_bracket_title_is_held_but_holder_is_not(self):
        # q129: #823 was titled "[hold until qfx3] ..." and slipped past startswith("[hold]").
        for title in ("[hold until qfx3] rule text", "[HOLD: needs William] x", "  [Hold] spaced", "[hold-ci] y"):
            self.fake.pr.update(title=title)
            self.fake.posts.clear()
            assert m.main() == 0 and not self.fake.posts, title
        for title in ("[holder] a real change", "hold the line: plain title"):
            self.fake.pr.update(title=title)
            self.fake.posts.clear()
            assert m.main() == 0 and self.fake.posts, f"{title} must still merge"


    def test_non_main_default(self):
        fake = self.fake
        fake.default = "master"
        assert m.main() == 0 and not fake.posts

    def test_missing_context(self):
        fake = self.fake
        m.CONTEXTS.write_text(REPO + "\tGate / *\n" + REPO + "\tgate / *\n")
        assert m.main() == 0 and not fake.posts

    def test_failing_context_latest(self):
        fake = self.fake
        fake.statuses.append(dict(id=2, context="Gate / test", status="failure"))
        assert m.main() == 0 and not fake.posts

    def test_missing_tier_critical_without_bill(self):
        fake = self.fake
        fake.level = None
        assert m.main() == 0 and not fake.posts
        assert "critical skip" in self.output.getvalue()



    def test_critical_old_sha_skip(self):
        fake = self.fake
        fake.level = "critical"
        fake.reviews = [review("b" * 40)]
        assert m.main() == 0 and not fake.posts

    def test_critical_head_approval_merge(self):
        fake = self.fake
        fake.level = "critical"
        fake.reviews = [review()]
        assert m.main() == 0 and fake.posts

    def test_later_request_changes(self):
        fake = self.fake
        fake.level = "unknown"
        fake.reviews = [review(state="REQUEST_CHANGES", number=2), review()]
        assert m.main() == 0 and not fake.posts

    def test_tool_merges_posts_head_commit_id(self):
        fake = self.fake
        assert m.main() == 0
        assert fake.posts == [{"Do": "merge", "head_commit_id": SHA, "delete_branch_after_merge": False}]

    def test_sibling_retried_next_run(self):
        f = self.fake
        f.pulls.append(dict(f.pr, number=2))
        f.code = 200
        assert m.main() == 0
        assert [p for p in f.calls if p.endswith("/merge")] == [f"/repos/{REPO}/pulls/1/merge"]
        assert f"{REPO}#2 {SHA[:12]} tool skip main moved, retry next run" in self.output.getvalue()
        path = m.STATE / "refused.json"
        assert not path.exists() or json.loads(path.read_text()) == {}

        f.pulls.pop(0)
        f.calls.clear()
        assert m.main() == 0
        assert [p for p in f.calls if p.endswith("/merge")] == [f"/repos/{REPO}/pulls/2/merge"]
        assert f"{REPO}#2 {SHA[:12]} tool merged gates passed" in self.output.getvalue()

    def check_repo_merges(self, names):
        f = self.fake
        m.REPOS.write_text("\n".join(names))
        for name in names[1:]:
            repo = "bill/" + name
            f.repos[repo] = [dict(f.pr, head=dict(sha=SHA, repo={"full_name": repo}))]
        assert m.main() == 0
        assert len(f.posts) == min(3, len(names))
        assert self.output.getvalue().count("merged gates passed") == len(f.posts)

    def test_merge_in_each_repo(self):
        self.check_repo_merges(["demo", "other"])

    def test_merge_limit_across_repos(self):
        self.check_repo_merges(["demo", "other", "third", "fourth"])
        assert "skip merge limit reached" in self.output.getvalue()


    def test_max_3_refusals_logged_and_counted_405(self):
        self.assert_limit(405)


    def test_max_3_refusals_logged_and_counted_409(self):
        self.assert_limit(409)


    def test_no_configured_contexts_all_success_merges(self):
        # 2A (X3/X5, William 12-18): an empty required set merges tool/sketch when every status on the head is green.
        fake = self.fake
        m.CONTEXTS.write_text("")
        assert m.main() == 0 and len(fake.posts) == 1
        assert "merged gates passed" in self.output.getvalue()

    def test_token_never_in_stdout_log_exception(self):
        fake = self.fake
        def fail(*args):
            raise RuntimeError(SECRET)
        self.replace(m, "http", fail)
        assert m.main() == 1
        out = self.output.getvalue()
        assert SECRET not in out + (m.STATE / "merge.log").read_text()

    def test_isolated_import(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, "-I", "-S", "-c",
                        "import sys; sys.path.insert(0, 'scripts/qf_merge'); import qf_merge"],
                       check=True)

    def test_real_gate_contexts(self):
        self.replace(m, "CONTEXTS", Path("config/qf-gate-contexts.txt"))
        gates = m.configuration()[1]
        assert gates["bill/spore"] == ["QF gate B / *"]
        assert len(gates["qf-canary/qf-restore-canary"]) == 2

    def test_capped_status_page_two_failure(self):
        f = self.fake
        f.statuses = [dict(f.statuses[0], id=i, context=f"Gate / {i}") for i in range(40)]
        f.statuses[-1]["status"] = "failure"
        assert m.main() == 0 and not f.posts
        assert "skip failed context" in self.output.getvalue()

    def test_unreconciled_total(self):
        self.fake.total = 40
        assert m.main() == 1 and not self.fake.posts
        assert "total_count" in self.output.getvalue()

    def test_mixed_offsets(self):
        f = self.fake
        early, late = "2026-01-01T12:00:00+05:00", "2026-01-01T08:00:00Z"
        f.statuses[0].update(created_at=late)
        f.statuses.append(dict(f.statuses[0], id=2, created_at=early, status="failure"))
        f.level = "critical"
        f.reviews = [dict(review(), submitted_at=late),
                     dict(review(state="REQUEST_CHANGES", number=2), submitted_at=early)]
        assert m.main() == 0 and len(f.posts) == 1

    def test_per_pr_error_full_log_lines(self):
        f = self.fake
        f.pulls = [dict(f.pr, number=1, title=None), dict(f.pr, number=2)]
        assert m.main() == 1 and len(f.posts) == 1
        lines = self.output.getvalue().splitlines()
        assert len(lines) == 2
        for i, outcome in enumerate(["error unexpected API failure", "merged gates passed"], 1):
            stamp = lines[i-1].split()[0]
            assert datetime.datetime.fromisoformat(stamp).utcoffset() == datetime.timedelta()
            assert lines[i-1] == f"{stamp} bill/demo#{i} {SHA[:12]} tool {outcome}"

    def test_status_requires_exact_head(self):
        with self.assertRaises(AssertionError):
            m.http(SECRET, "GET", f"/repos/{REPO}/commits/wrong/status?page=1")

    def test_403_head_cooldown(self):
        self.fake.code = 403
        assert m.main() == 1
        assert len(self.fake.posts) == 1
        assert m.main() == 0
        assert len(self.fake.posts) == 1
        assert "skip cooldown" in self.output.getvalue()

    def test_refused_head_cooldown(self):
        f = self.fake
        f.code = 409
        with patch("time.time", return_value=100):
            assert m.main() == 0
        path = m.STATE / "refused.json"
        assert json.loads(path.read_text()) == {"bill/demo#1": SHA}
        with patch("time.time", return_value=86499):
            assert m.main() == 0 and len(f.posts) == 1
            assert "skip cooldown" in self.output.getvalue()
        with patch("time.time", return_value=86500):
            assert m.main() == 0 and len(f.posts) == 2
            f.pr["head"]["sha"] = "b" * 40
            f.code = 204
            assert m.main() == 0 and len(f.posts) == 3
            assert json.loads(path.read_text()) == {}

    def test_capped_pulls_and_reviews(self):
        f = self.fake
        f.level = "critical"
        original = m.http

        def capped(token, method, path, body=None):
            if "/pulls?" in path or "/reviews?" in path:
                start = (int(path.split("page=")[1]) - 1) * 30
                if "/pulls?" in path:
                    rows = [dict(f.pr, number=i, draft=i < 40) for i in range(1, 41)]
                else:
                    rows = [review(number=i) for i in range(1, 41)]
                    rows[-1]["state"] = "REQUEST_CHANGES"
                return 200, {"rows": rows[start:start+30], "total_count": 40}
            return original(token, method, path, body)

        self.replace(m, "http", capped)
        assert m.main() == 0 and not f.posts
        assert f"{REPO}#40 {SHA[:12]} critical skip bill approval required" in self.output.getvalue()

    def test_repo_own_contexts_merge(self):
        f = self.fake
        contexts = ["ci / test (3.11) (pull_request)", "ci / first-run (pull_request)"]
        m.CONTEXTS.write_text("")
        f.protection = {"enable_status_check": True, "status_check_contexts": contexts}
        f.statuses = [dict(id=i, context=ctx, status="success") for i, ctx in enumerate(contexts, 1)]
        assert m.main() == 0 and len(f.posts) == 1

    def test_empty_set_pending_status_skipped(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.protection = {"enable_status_check": True, "status_check_contexts": []}
        f.statuses.append(dict(id=2, context="ci / test", status="pending"))
        assert m.main() == 0 and not f.posts
        assert "skip no required gates: ci / test pending" in self.output.getvalue()

    def test_empty_set_latest_failure_skipped(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses.append(dict(id=2, context="Gate / test", status="failure", created_at="2026-12-18T10:00:00Z"))
        assert m.main() == 0 and not f.posts
        assert "skip no required gates: Gate / test failure" in self.output.getvalue()

    def test_empty_set_error_status_skipped(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = [dict(id=1, context="ci / x", status="error")]
        assert m.main() == 0 and not f.posts

    def test_empty_set_no_status_fresh_pr_waits(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = []
        now = datetime.datetime.now(datetime.timezone.utc)
        f.pr["updated_at"] = (now - datetime.timedelta(minutes=5)).isoformat()
        assert m.main() == 0 and not f.posts
        assert "skip no required gates: quiet period" in self.output.getvalue()

    def test_null_statuses_with_zero_total_is_empty(self):
        # Real Gitea 28.4.0 shape for a commit with no statuses.
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = []
        real = m.http
        def null_rows(token, method, path, body=None):
            code, data = real(token, method, path, body)
            if "/status?" in path:
                data = dict(data, statuses=None)
            return code, data
        self.replace(m, "http", null_rows)
        assert m.main() == 0 and not f.posts
        assert "skip no required gates: quiet period" in self.output.getvalue()

    def test_null_statuses_with_nonzero_total_is_error(self):
        f = self.fake
        f.total = 3
        real = m.http
        def null_rows(token, method, path, body=None):
            code, data = real(token, method, path, body)
            if "/status?" in path:
                data = dict(data, statuses=None)
            return code, data
        self.replace(m, "http", null_rows)
        assert m.main() != 0 and not f.posts

    def test_empty_set_no_status_missing_updated_at_waits(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = []
        assert m.main() == 0 and not f.posts
        assert "skip no required gates: quiet period" in self.output.getvalue()

    def test_empty_set_no_status_quiet_pr_merges(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = []
        now = datetime.datetime.now(datetime.timezone.utc)
        f.pr["updated_at"] = (now - datetime.timedelta(minutes=m.QUIET_MINUTES + 1)).isoformat()
        assert m.main() == 0 and len(f.posts) == 1

    def test_empty_set_critical_still_needs_bill(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.level = "critical"
        assert m.main() == 0 and not f.posts
        assert "bill approval required" in self.output.getvalue()
        f.reviews = [review()]
        assert m.main() == 0 and len(f.posts) == 1

    def test_none_gates_value_skipped(self):
        f = self.fake
        f.protection = {"enable_status_check": True, "status_check_contexts": []}
        f.statuses.append(dict(id=2, context="ci / test", status="pending"))
        with patch.object(m, "configuration", return_value=([REPO], {REPO: None})):
            assert m.main() == 0 and not f.posts
        assert "no required gates: ci / test pending" in self.output.getvalue()

    def test_status_check_disabled_ignores_contexts(self):
        f = self.fake
        m.CONTEXTS.write_text("")
        f.protection = {"enable_status_check": False,
                        "status_check_contexts": ["ci / test (3.11) (pull_request)"]}
        # The disabled rule's contexts are not required, but the empty-set rule still reads every status.
        f.statuses = [dict(id=1, context="ci / test (3.11) (pull_request)", status="failure")]
        assert m.main() == 0 and not f.posts
        assert "no required gates: ci / test (3.11) (pull_request) failure" in self.output.getvalue()

    def test_config_extras_added(self):
        f = self.fake
        f.protection = {"enable_status_check": True,
                        "status_check_contexts": ["ci / first-run (pull_request)"]}
        m.CONTEXTS.write_text(REPO + "\tQF gate B / *\n")
        f.statuses = [dict(id=1, context="ci / first-run (pull_request)", status="success")]
        assert m.main() == 0 and not f.posts
        assert "missing context QF gate B / *" in self.output.getvalue()
        f.statuses.append(dict(id=2, context="QF gate B / check", status="success"))
        assert m.main() == 0 and len(f.posts) == 1

    def test_missing_main_protection_skipped(self):
        f = self.fake
        f.protection = None
        assert m.main() == 0 and not f.posts
        assert "no main protection" in self.output.getvalue()
