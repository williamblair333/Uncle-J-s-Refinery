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
            if "/branches/" in path:
                name = path.split("/branches/")[1]
                on = name in f.protected and f.protection is not None
                return 200, {"name": name, "protected": on, **(f.protection if on else {})}
            if "?ref=" in path:
                assert "/contents/.quality/tier?ref=" in path
                level = f.level if path.endswith("?ref=main") else f.levels.get(path.split("?ref=")[1])
                if not level:
                    return 404, {}
                return 200, {"content": base64.b64encode(("# tier\n" + level).encode())}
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
        f.protected = {"main"}
        f.levels = {}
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

    # ---- q172: the default branch, whatever it's called (gitea-infra trunk, M2TWEOP-library master, ...) ----

    def trunk(self, name="trunk", setup=True, level="tool"):
        f = self.fake
        f.default = name
        f.protected = {name}
        f.levels = {name: level}
        f.pr["base"] = {"ref": name}
        if setup:
            (m.STATE / "branches.json").write_text(json.dumps({REPO: name}))
        return f

    def test_default_branch_not_called_main_merges_once_set_up(self):
        for name in ("trunk", "master", "skillforge-v04", "release/v4"):
            f = self.trunk(name)
            f.posts.clear()
            assert m.main() == 0 and len(f.posts) == 1, name

    def test_tier_is_read_from_the_default_branch_not_main(self):
        f = self.trunk(level=None)
        f.level = "tool"   # main says tool; trunk has no tier file, so critical
        assert m.main() == 0 and not f.posts
        assert "critical skip bill approval required" in self.output.getvalue()
        f.reviews = [review("b" * 40)]
        assert m.main() == 0 and not f.posts, "an approval on another head doesn't count"
        f.reviews = [review()]
        assert m.main() == 0 and len(f.posts) == 1

    def test_required_contexts_come_from_the_default_branch(self):
        f = self.trunk()
        f.protection = {"enable_status_check": True, "status_check_contexts": ["ci / trunk only"]}
        assert m.main() == 0 and not f.posts
        assert "missing context ci / trunk only" in self.output.getvalue()

    def test_unprotected_default_branch_never_merges(self):
        f = self.trunk()
        f.protected = {"main"}
        f.reviews = [review()]
        assert m.main() == 0 and not f.posts
        assert "skip no trunk protection" in self.output.getvalue()

    def test_a_branch_qfmc_never_set_up_never_merges(self):
        f = self.trunk(setup=False)
        f.reviews = [review()]
        assert m.main() == 0 and not f.posts
        assert "skip default branch trunk not set up by qfmc" in self.output.getvalue()

    def test_default_branch_changed_since_qfmc_never_merges(self):
        for recorded, now in (("trunk", "main"), ("main", "trunk"), ("trunk", "Trunk")):
            f = self.trunk(now)
            f.level = "tool"
            (m.STATE / "branches.json").write_text(json.dumps({REPO: recorded}))
            assert m.main() == 0 and not f.posts, (recorded, now)
            assert f"skip default branch {now} not set up by qfmc" in self.output.getvalue()

    def test_pr_into_main_is_skipped_when_the_default_is_another_branch(self):
        f = self.trunk()
        f.protected = {"main", "trunk"}
        f.pr["base"] = {"ref": "main"}
        assert m.main() == 0 and not f.posts
        assert "skip non-default base" in self.output.getvalue()

    def test_a_repo_missing_from_an_existing_list_never_merges_not_even_into_main(self):
        # qfmc left it out on purpose, or is halfway through an apply ({}): only an absent file means "all main".
        for listed in ({}, {"bill/other": "main"}):
            (m.STATE / "branches.json").write_text(json.dumps(listed))
            assert m.main() == 0 and not self.fake.posts, listed
            assert "skip default branch main not set up by qfmc" in self.output.getvalue()
        (m.STATE / "branches.json").unlink()
        assert m.main() == 0 and len(self.fake.posts) == 1

    def test_unreadable_branch_list_stops_the_run(self):
        for text in ("{", "[]", '{"bill/demo": 1}'):
            (m.STATE / "branches.json").write_text(text)
            assert m.main() == 2 and not self.fake.calls, text

    # ---- q172: say so, once a day, when a green PR has sat for 3 days ----

    def observe(self, start, hours, step=0.5):
        """Run the bot every `step` hours; return the stuck lines it logged."""
        mark = len(self.output.getvalue())
        for i in range(int(hours / step) + 1):
            with patch("time.time", return_value=start + i * step * 3600):
                m.main()
        return [line for line in self.output.getvalue()[mark:].splitlines() if " stuck: " in line]

    def test_stuck_pr_logged_after_3_days_then_once_a_day(self):
        self.fake.level = "critical"
        assert self.observe(1e9, 71.5) == []
        lines = self.observe(1e9 + 72 * 3600, 23.5)
        assert len(lines) == 1, lines
        assert lines[0].endswith(
            f"{REPO}#1 {SHA[:12]} critical stuck: mergeable and green for 3 days, skip bill approval required")
        assert len(self.observe(1e9 + 96 * 3600, 23.5)) == 1
        assert not self.fake.posts

    def test_stuck_covers_prs_skipped_before_their_gates_are_read(self):
        f = self.fake
        cases = {
            "non-default base": lambda: f.pr.update(base={"ref": "next"}),
            "fork": lambda: f.pr.update(head={"sha": SHA, "repo": {"full_name": "other/demo"}}),
            "no main protection": lambda: setattr(f, "protected", set()),
            "default branch trunk not set up by qfmc": lambda: self.trunk(setup=False),
        }
        for why, change in cases.items():
            pr, protected, default = dict(f.pr), f.protected, f.default
            change()
            (m.STATE / "stuck.json").unlink(missing_ok=True)
            lines = self.observe(1e9, 73)
            assert len(lines) == 1 and lines[0].endswith("skip " + why), (why, lines)
            f.pr.clear()
            f.pr.update(pr)
            f.protected, f.default = protected, default

    def test_stuck_names_a_refusal_not_just_cooldown(self):
        self.fake.code = 405
        lines = self.observe(1e9, 73)
        assert len(lines) == 1 and lines[0].endswith("skip cooldown (Gitea refused this head: see its refused line)")

    def test_stuck_ignores_held_draft_red_and_unmergeable(self):
        f = self.fake
        f.level = "critical"
        for change in (dict(title="[hold until X] y"), dict(labels=[{"name": "hold"}]), dict(draft=True),
                       dict(title="WIP: y"), dict(mergeable=False)):
            pr = dict(f.pr)
            f.pr.update(change)
            assert self.observe(1e9, 73, 0.9) == [], change
            f.pr.clear()
            f.pr.update(pr)
        f.statuses[0]["status"] = "failure"
        assert self.observe(1e9, 73, 0.9) == []

    def test_stuck_counts_a_head_with_no_status_even_after_comments(self):
        # gitea-infra has no CI, and a comment moves updated_at, which only the quiet period may care about.
        f = self.fake
        m.CONTEXTS.write_text("")
        f.statuses = []
        f.pr["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        assert len(self.observe(1e9, 73)) == 1

    def test_stuck_clock_restarts_on_a_new_head_or_a_long_gap_not_on_a_blip(self):
        f = self.fake
        f.level = "critical"
        assert self.observe(1e9, 70) == []
        f.pr["mergeable"] = False   # Gitea rechecks mergeability whenever the base moves
        assert self.observe(1e9 + 70.5 * 3600, 0) == []
        f.pr["mergeable"] = True
        assert len(self.observe(1e9 + 71 * 3600, 2)) == 1
        f.pr["head"]["sha"] = "b" * 40
        assert self.observe(1e9 + 73.5 * 3600, 71) == []
        assert self.observe(1e9 + 150 * 3600, 71) == []   # 5.5 h unseen: not known to be green all along

    def test_a_broken_stuck_file_or_check_never_stops_a_merge(self):
        f = self.fake
        for text in ("{", "[]", '{"bill/demo#2": 1}'):
            (m.STATE / "stuck.json").write_text(text)
            f.posts.clear()
            f.pulls = [dict(f.pr, number=2, base={"ref": "next"}), f.pr]
            assert m.main() == 0 and len(f.posts) == 1, text
        self.replace(m, "contexts", lambda *a: (_ for _ in ()).throw(RuntimeError(SECRET)))
        f.pulls = [dict(f.pr, number=2, base={"ref": "next"})]
        assert m.main() == 0
        assert "stuck check failed" in self.output.getvalue() and SECRET not in self.output.getvalue()

    def test_stuck_uses_the_statuses_the_gate_check_fetched(self):
        self.fake.level = "critical"
        assert m.main() == 0
        assert sum("/status?" in path for path in self.fake.calls) == 1

    def test_one_damaged_stuck_record_leaves_the_others(self):
        self.fake.level = "critical"
        start = 1e9
        assert self.observe(start, 71.5) == []
        path = m.STATE / "stuck.json"
        good = json.loads(path.read_text())
        now = start + 72 * 3600
        entry = good[f"{REPO}#1"]
        for bad in (1, None, {}, {"sha": SHA}, {**entry, "since": "x"}, {**entry, "since": float("nan")},
                    {**entry, "seen": now * 2}):
            path.write_text(json.dumps({"bill/demo#0": bad, **good}))
            assert len(self.observe(now, 0)) == 1, bad
            assert list(json.loads(path.read_text())) == [f"{REPO}#1"], bad

    def test_a_new_head_restarts_the_clock_even_while_it_is_red_or_held(self):
        f = self.fake
        f.level = "critical"
        for hide in (lambda: f.statuses[0].update(status="pending"), lambda: f.pr.update(title="[hold] x"),
                     lambda: f.pr.update(mergeable=False)):
            (m.STATE / "stuck.json").unlink(missing_ok=True)
            assert self.observe(1e9, 71.5) == []
            f.pr["head"]["sha"] = "b" * 40
            hide()
            assert self.observe(1e9 + 71.6 * 3600, 0) == []
            f.pr["head"]["sha"] = SHA   # pushed back within the hour
            f.statuses[0]["status"] = "success"
            f.pr.update(title="change", mergeable=True)
            assert self.observe(1e9 + 72 * 3600, 3) == []

    def test_stuck_file_forgets_closed_prs(self):
        self.fake.level = "critical"
        self.observe(1e9, 1)
        assert json.loads((m.STATE / "stuck.json").read_text())
        self.fake.pulls = []
        self.observe(1e9 + 3 * 3600, 0)
        assert json.loads((m.STATE / "stuck.json").read_text()) == {}
