"""Unit tests for break_glass.py (standard library only, no network)."""

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error

import break_glass

FAKE_TOKEN = "SECRET_BREAK_GLASS_TOKEN_987654"
# A scoped-workflow status name, in parts (whole, the older secret scan reads it as high entropy).
GATE = "qf-canary/gates: " + "QF gate / "
FLOOR = GATE + "floor (pull_request)"


def _sample_rule(**overrides):
    rule = {
        "rule_name": "main",
        "enable_push": False,
        "enable_push_whitelist": False,
        "push_whitelist_usernames": [],
        "enable_merge_whitelist": True,
        "merge_whitelist_usernames": ["alice", "bob"],
        "enable_status_check": True,
        "status_check_contexts": ["ci/test", "ci/lint"],
        "protected_file_patterns": "council/*.md",
        "block_admin_merge_override": True,
        "extra_server_field": "should-not-be-sent",
        "created_at": "2026-01-01T00:00:00Z",
    }
    rule.update(overrides)
    return rule


class BreakGlassTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.home_path = Path(self.tmpdir.name)
        self.calls = []

    def _run_main(self, argv, fake_api):
        stdout = io.StringIO()
        stderr = io.StringIO()

        def with_no_statuses(method, path, body=None):
            # Tests that don't model the PR's statuses see none (the runner-down case). Status reads carry
            # ?limit=&page=; fakes that don't page see the bare path and answer page 1 only.
            if method == "GET" and "/status?" in path and not getattr(fake_api, "pages", False):
                if not path.endswith("page=1"):
                    return 200, {"statuses": []}
                path = path.split("?", 1)[0]
            try:
                return fake_api(method, path, body)
            except AssertionError:
                if method == "GET" and "/commits/" in path and path.endswith("/status"):
                    return 200, {"statuses": []}
                raise

        with (
            mock.patch.object(break_glass, "api", side_effect=with_no_statuses),
            mock.patch.object(break_glass, "get_token", return_value=FAKE_TOKEN),
            mock.patch.object(Path, "home", return_value=self.home_path),
            mock.patch("time.sleep") as mock_sleep,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            rc = break_glass.main(argv)
        out = stdout.getvalue()
        err = stderr.getvalue()
        self.assertNotIn(FAKE_TOKEN, out)
        self.assertNotIn(FAKE_TOKEN, err)
        return rc, out, err, mock_sleep

    def _pr_api(self, merge=(200, {"merged": True})):
        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path == "/api/v1/repos/bill/demo/pulls/42":
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "deadbeef"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path == "/api/v1/repos/bill/demo/branch_protections":
                return 200, [_sample_rule()]
            if method == "POST" and path.endswith("/statuses/deadbeef"):
                return 201, {}
            if method == "PATCH":
                return 200, {}
            if method == "POST" and path.endswith("/pulls/42/merge"):
                return merge
            raise AssertionError(f"Unexpected call: {method} {path}")
        return fake_api

    def test_head_other_than_the_approved_one_is_refused_before_any_write(self):
        rc, _, err, _ = self._run_main(["bill/demo", "42", "approved", "--head", "cafef00d"], self._pr_api())
        self.assertEqual(rc, 2)
        self.assertIn("not the approved cafef00d", err)
        self.assertFalse([c for c in self.calls if c[0] != "GET"])

    def test_the_approved_head_goes_through(self):
        rc, _, _, _ = self._run_main(["bill/demo", "42", "approved", "--head", "deadbeef"], self._pr_api())
        self.assertEqual(rc, 0)

    def test_a_head_that_moved_before_the_merge_is_not_merged_and_protection_is_restored(self):
        moved = (409, {"message": "head out of date"})
        rc, _, err, _ = self._run_main(["bill/demo", "42", "approved"], self._pr_api(merge=moved))
        self.assertEqual(rc, 1)
        self.assertIn("head moved", err)
        self.assertIn("RESTORED OK", err)
        self.assertEqual(len([c for c in self.calls if c[1].endswith("/merge")]), 1)   # 409 is not retried

    def test_a_second_break_glass_on_the_same_repo_waits_then_refuses(self):
        import fcntl
        root = self.home_path / ".local" / "state" / "quality-framework"
        root.mkdir(parents=True)
        with open(root / "break-glass-bill_demo.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with mock.patch.dict(os.environ, {"QF_BREAK_GLASS_LOCK_WAIT": "0"}):
                rc, _, err, _ = self._run_main(["bill/demo", "42", "approved"], self._pr_api())
        self.assertEqual(rc, 2)
        self.assertIn("still holds the lock", err)
        self.assertEqual(self.calls, [])   # nothing read or written while another run holds the repo

    def test_happy_path_status_before_relax_and_sorted_list_verify(self):
        saved_rule = _sample_rule()
        # Return status_check_contexts in reverse order on verify GET to test sorted-list comparison.
        restored_rule = _sample_rule(status_check_contexts=["ci/lint", "ci/test"])
        rules_calls = 0

        def fake_api(method, path, body=None):
            nonlocal rules_calls
            self.calls.append((method, path, body))
            if method == "GET" and path == "/api/v1/repos/bill/demo/pulls/42":
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "deadbeef"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path == "/api/v1/repos/bill/demo/branch_protections":
                rules_calls += 1
                return 200, [saved_rule if rules_calls == 1 else restored_rule]
            if method == "POST" and path == "/api/v1/repos/bill/demo/statuses/deadbeef":
                return 201, {"state": "success"}
            if method == "PATCH" and path == "/api/v1/repos/bill/demo/branch_protections/main":
                return 200, {}
            if method == "POST" and path == "/api/v1/repos/bill/demo/pulls/42/merge":
                return 200, {"merged": True}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, out, err, _ = self._run_main(["bill/demo", "42", "runner down"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("RESTORED OK", err)

        merge_payloads = [
            body for method, path, body in self.calls
            if method == "POST" and path == "/api/v1/repos/bill/demo/pulls/42/merge"
        ]
        self.assertEqual(merge_payloads, [
            {"Do": "merge", "head_commit_id": "deadbeef", "MergeMessageField": "Merged-by: break_glass.py"},
        ])

        post_status_idx = next(
            i for i, (m, p, _) in enumerate(self.calls)
            if m == "POST" and p.endswith("/statuses/deadbeef")
        )
        patch_relax_idx = next(
            i for i, (m, p, b) in enumerate(self.calls)
            if m == "PATCH" and p.endswith("/branch_protections/main") and b.get("enable_status_check") is False
        )
        self.assertLess(post_status_idx, patch_relax_idx)

        # Check saved rule file and log permissions
        saved_path = Path(out.strip().splitlines()[0])
        self.assertTrue(saved_path.exists())
        self.assertEqual(stat.S_IMODE(saved_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(saved_path.parent.stat().st_mode), 0o700)

        log_path = self.home_path / ".local" / "state" / "quality-framework" / "break-glass.log"
        self.assertTrue(log_path.exists())
        self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)
        log_entry = json.loads(log_path.read_text(encoding="utf-8").strip())
        self.assertTrue(log_entry["merge_result"]["merged"])
        self.assertTrue(log_entry["restore_ok"])

    def test_merge_405_six_times_restores_and_exits_1(self):
        saved_rule = _sample_rule()
        merge_attempts = 0

        def fake_api(method, path, body=None):
            nonlocal merge_attempts
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/7"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "abc123"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/7/merge"):
                merge_attempts += 1
                return 405, {"message": "not mergeable yet"}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, mock_sleep = self._run_main(["bill/demo", "7", "retry test"], fake_api)
        self.assertEqual(rc, 1)
        self.assertEqual(merge_attempts, 6)
        self.assertEqual(mock_sleep.call_count, 5)
        self.assertIn("RESTORED OK", err)

        patch_calls = [b for m, p, b in self.calls if m == "PATCH" and p.endswith("/branch_protections/main")]
        self.assertEqual(len(patch_calls), 2)
        self.assertTrue(patch_calls[1]["enable_status_check"])

    def test_merge_raises_restore_ok_exits_1_and_restore_fail_exits_3(self):
        saved_rule = _sample_rule()

        def make_fake_api(verify_matches: bool):
            rules_calls = 0

            def fake_api(method, path, body=None):
                nonlocal rules_calls
                self.calls.append((method, path, body))
                if method == "GET" and path.endswith("/pulls/9"):
                    return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "abc123"}}
                if method == "GET" and path == "/api/v1/user":
                    return 200, {"login": "bill"}
                if method == "GET" and path.endswith("/branch_protections"):
                    rules_calls += 1
                    if rules_calls == 1 or verify_matches:
                        return 200, [saved_rule]
                    return 200, [_sample_rule(enable_status_check=False)]
                if method == "POST" and "/statuses/" in path:
                    return 201, {}
                if method == "PATCH" and path.endswith("/branch_protections/main"):
                    return 200, {}
                if method == "POST" and path.endswith("/pulls/9/merge"):
                    raise urllib.error.URLError(f"connection reset ({FAKE_TOKEN})")
                raise AssertionError(f"Unexpected call: {method} {path}")

            return fake_api

        rc_ok, _, err_ok, _ = self._run_main(["bill/demo", "9", "network blip"], make_fake_api(True))
        self.assertEqual(rc_ok, 1)
        self.assertIn("RESTORED OK", err_ok)

        self.calls.clear()
        rc_fail, _, err_fail, _ = self._run_main(["bill/demo", "9", "network blip"], make_fake_api(False))
        self.assertEqual(rc_fail, 3)
        self.assertIn("RESTORE FAILED", err_fail)

    def _merge_landed_fake_api(self, pr, merge_outcome):
        """The PR reads open/unmerged until the merge POST has been called once; after that it reads merged.
        merge_outcome(n) is called on the n-th merge POST and returns or raises like api()."""
        saved_rule = _sample_rule()
        state = {"posts": 0}

        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith(f"/pulls/{pr}"):
                return 200, {"state": "closed" if state["posts"] else "open", "merged": bool(state["posts"]),
                             "base": {"ref": "main"}, "head": {"sha": "abc123"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith(f"/pulls/{pr}/merge"):
                state["posts"] += 1
                return merge_outcome(state["posts"])
            raise AssertionError(f"Unexpected call: {method} {path}")

        return fake_api

    def _log_entry(self):
        log_path = self.home_path / ".local" / "state" / "quality-framework" / "break-glass.log"
        return json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[-1])

    def test_merge_timeout_but_landed_reads_back_merged(self):
        # Refinery PR #477, 2026-12-04: the merge POST timed out client-side, yet the PR merged (8cd6e1f).
        # The old code logged merged=False and exited 1.
        def outcome(n):
            raise TimeoutError("timed out")

        rc, _, err, _ = self._run_main(["bill/demo", "11", "timeout"], self._merge_landed_fake_api(11, outcome))
        self.assertEqual(rc, 0)
        self.assertIn("RESTORED OK", err)
        entry = self._log_entry()
        self.assertTrue(entry["merge_result"]["merged"])
        self.assertIn("PR read back as merged", entry["merge_result"]["message"])

    def test_merge_405_after_earlier_attempt_landed_reads_back_merged(self):
        # The first POST merged the PR but came back 405 (the fake marks it merged from the first POST on);
        # the retry is refused 405 as well (the shape of #477's retry). After the second refusal the PR is
        # re-read, reads merged, and that is success: no third POST.
        def outcome(n):
            return 405, {"message": "pull request already merged"}

        rc, _, err, mock_sleep = self._run_main(["bill/demo", "12", "lost reply"],
                                                self._merge_landed_fake_api(12, outcome))
        self.assertEqual(rc, 0)
        self.assertEqual(mock_sleep.call_count, 1)
        merge_posts = [c for c in self.calls if c[0] == "POST" and c[1].endswith("/pulls/12/merge")]
        self.assertEqual(len(merge_posts), 2)
        self.assertTrue(self._log_entry()["merge_result"]["merged"])

    def test_merge_timeout_while_gitea_still_merging_polls_until_merged(self):
        # The likely #477 case: the client times out while Gitea is still merging. The first read-back says
        # unmerged, the second says merged: that is success, after one poll delay.
        saved_rule = _sample_rule()
        pr_gets = 0

        def fake_api(method, path, body=None):
            nonlocal pr_gets
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/16"):
                pr_gets += 1
                merged = pr_gets >= 3  # 1: main()'s initial read; 2: first read-back; 3: second read-back
                return 200, {"state": "closed" if merged else "open", "merged": merged,
                             "base": {"ref": "main"}, "head": {"sha": "abc123"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/16/merge"):
                raise TimeoutError("timed out")
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, mock_sleep = self._run_main(["bill/demo", "16", "still merging"], fake_api)
        self.assertEqual(rc, 0)
        self.assertEqual(pr_gets, 3)
        mock_sleep.assert_called_once_with(break_glass.MERGE_READBACK_DELAY_S)
        self.assertIn("RESTORED OK", err)
        self.assertTrue(self._log_entry()["merge_result"]["merged"])

    def test_merge_reply_cut_off_mid_read_reads_back_merged(self):
        # urlopen's resp.read() can raise http.client.IncompleteRead, which is not an OSError.
        def outcome(n):
            raise http.client.IncompleteRead(b"{\"mer")

        rc, _, _, _ = self._run_main(["bill/demo", "14", "cut off"], self._merge_landed_fake_api(14, outcome))
        self.assertEqual(rc, 0)
        self.assertTrue(self._log_entry()["merge_result"]["merged"])

    def test_first_405_does_not_reread_the_pr(self):
        # The usual path (405 while the relaxed rule settles, then 200) costs no extra GET.
        saved_rule = _sample_rule()
        pr_gets = 0
        posts = 0

        def fake_api(method, path, body=None):
            nonlocal pr_gets, posts
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/15"):
                pr_gets += 1
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "abc123"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/15/merge"):
                posts += 1
                return (405, {"message": "not yet"}) if posts == 1 else (200, {})
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, _, _ = self._run_main(["bill/demo", "15", "settling"], fake_api)
        self.assertEqual(rc, 0)
        self.assertEqual(posts, 2)
        self.assertEqual(pr_gets, 1)  # only main()'s initial read

    def test_merge_reread_error_counts_as_not_merged(self):
        # If the re-read itself fails, the result stays "not merged" (exit 1): never claim a merge unseen.
        saved_rule = _sample_rule()
        pr_gets = 0

        def fake_api(method, path, body=None):
            nonlocal pr_gets
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/13"):
                pr_gets += 1
                if pr_gets == 1:
                    return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "abc123"}}
                raise urllib.error.URLError("still down")
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/13/merge"):
                raise TimeoutError("timed out")
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, _ = self._run_main(["bill/demo", "13", "down"], fake_api)
        self.assertEqual(rc, 1)
        self.assertIn("RESTORED OK", err)
        self.assertFalse(self._log_entry()["merge_result"]["merged"])

    def test_verify_mismatch_exits_3_and_prints_restore_failed(self):
        saved_rule = _sample_rule()
        rules_calls = 0

        def fake_api(method, path, body=None):
            nonlocal rules_calls
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/5"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha5"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                rules_calls += 1
                if rules_calls == 1:
                    return 200, [saved_rule]
                return 200, [_sample_rule(protected_file_patterns="")]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/5/merge"):
                return 200, {"merged": True}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, _ = self._run_main(["bill/demo", "5", "check mismatch"], fake_api)
        self.assertEqual(rc, 3)
        self.assertIn("RESTORE FAILED", err)
        self.assertIn("protected_file_patterns", err)

    def test_failed_required_check_refused_before_any_change(self):
        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/12"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha12"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [_sample_rule()]
            if method == "GET" and path.endswith("/commits/sha12/status"):
                return 200, {"statuses": [{"context": "ci/test", "status": "failure"},
                                          {"context": "other", "status": "error"}]}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, _ = self._run_main(["bill/demo", "12", "failed check"], fake_api)
        self.assertEqual(rc, 2)
        self.assertIn("required check failed (ci/test)", err)
        self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in self.calls))

    def _scoped_api(self, statuses, merge_reply=None):
        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/20"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha20"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [_sample_rule(status_check_contexts=["ci/test"])]
            if method == "GET" and path.endswith("/commits/sha20/status"):
                return 200, {"statuses": statuses}
            if merge_reply is not None:
                return merge_reply(method, path, body)
            raise AssertionError(f"Unexpected call: {method} {path}")
        return fake_api

    def test_pending_scoped_workflow_context_refused_before_any_change(self):
        # AT7 2026-12-10: an org-level Scoped Workflow "Required" is enforced outside branch protection
        # (Gitea services/pull/commit_status.go IsPullCommitStatusPass -> EffectiveRequiredContexts), so relaxing
        # the rule can't get the merge through while that context is pending.
        for state in ("pending", "failure", "error"):
            with self.subTest(state=state):
                self.calls = []
                fake_api = self._scoped_api([
                    {"context": "ci/test", "status": "pending"},
                    {"context": "qf-canary/qf-a2-canary-gates: QF gate / floor (pull_request)", "status": state},
                ])
                rc, _, err, _ = self._run_main(["qf-canary/demo", "20", "runner down", "--scoped-required",
                                                "qf-canary=qf-canary/qf-a2-canary-gates: QF gate / *"], fake_api)
                self.assertEqual(rc, 2)
                self.assertIn("required by a Scoped Workflow outside branch protection", err)
                self.assertIn("qf-canary/qf-a2-canary-gates: QF gate / *", err)
                self.assertIn("owner unticks Required, or (William's decision) delete-rule route via gate_bootstrap",
                              err)
                self.assertFalse(any(m in ("POST", "PATCH", "DELETE") for m, _, _ in self.calls))

    def test_successful_scoped_context_and_plain_extra_contexts_do_not_refuse(self):
        # A passed scoped context isn't in the way; a non-required context without the "owner/repo: " shape is
        # ordinary CI that Gitea doesn't enforce, so it mustn't block the emergency path.
        fake_api = self._scoped_api([
            {"context": "ci/test", "status": "pending"},
            {"context": "qf-canary/qf-a2-canary-gates: QF gate / floor (pull_request)", "status": "success"},
            {"context": "ci / check (pull_request)", "status": "failure"},
        ])
        rc, out, _, _ = self._run_main(["qf-canary/demo", "20", "runner down", "--dry-run"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out)

    def test_known_scoped_pattern_with_no_status_is_refused(self):
        # agy review: Gitea blocks on a required pattern no status matches yet, not only on a pending one.
        with mock.patch.dict(os.environ, {"QF_SCOPED_REQUIRED": "other=x/y: *;qf-canary=qf-canary/gates: QF gate / *"}):
            rc, _, err, _ = self._run_main(["qf-canary/demo", "20", "runner down"],
                                           self._scoped_api([{"context": "ci/test", "status": "pending"}]))
        self.assertEqual(rc, 2)
        self.assertIn("refused: qf-canary/gates: QF gate / *: required by a Scoped Workflow", err)
        self.assertFalse(any(m in ("POST", "PATCH", "DELETE") for m, _, _ in self.calls))

    def test_skipped_scoped_status_passes_and_other_owners_patterns_are_ignored(self):
        fake_api = self._scoped_api([{"context": "qf-canary/gates: QF gate / floor (pull_request)", "status": "skipped"}])
        rc, out, _, _ = self._run_main(["qf-canary/demo", "20", "x", "--dry-run", "--scoped-required",
                                        "qf-canary=qf-canary/gates: QF gate / *", "--scoped-required",
                                        "bill=bill/gates: *"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out)

    def test_unknown_scoped_looking_context_warns_and_goes_on(self):
        fake_api = self._scoped_api([{"context": "qf-canary/gates: QF gate / floor (pull_request)", "status": "pending"}])
        rc, out, err, _ = self._run_main(["qf-canary/demo", "20", "x", "--dry-run"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("warning: " + FLOOR + " looks like a Scoped Workflow", err)

    def test_warning_or_glob_matched_failure_is_refused(self):
        # Codex review: Gitea counts warning as failure, and the rule's contexts are globs.
        for rule_contexts, status in ((["ci/test"], "warning"), (["ci/*"], "error")):
            with self.subTest(status=status):
                self.calls = []

                def fake_api(method, path, body=None, rule_contexts=rule_contexts, status=status):
                    self.calls.append((method, path, body))
                    if method == "GET" and path.endswith("/pulls/21"):
                        return 200, {"state": "open", "merged": False, "base": {"ref": "main"},
                                     "head": {"sha": "sha21"}}
                    if method == "GET" and path == "/api/v1/user":
                        return 200, {"login": "bill"}
                    if method == "GET" and path.endswith("/branch_protections"):
                        return 200, [_sample_rule(status_check_contexts=rule_contexts)]
                    if method == "GET" and path.endswith("/commits/sha21/status"):
                        return 200, {"statuses": [{"context": "ci/test", "status": status}]}
                    raise AssertionError(f"Unexpected call: {method} {path}")
                rc, _, err, _ = self._run_main(["bill/demo", "21", "x"], fake_api)
                self.assertEqual(rc, 2)
                self.assertIn("required check failed (ci/test)", err)
                self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in self.calls))

    def test_statuses_are_read_past_the_first_page(self):
        # agy + Codex review: Gitea pages the combined status; read until an empty page, so a pending scoped
        # check on page 2 is seen even when page 1 already holds a green one.
        pages = {1: [{"context": "qf-canary/gates: QF gate / floor (pull_request)", "status": "success"}]
                 + [{"context": f"ci/job-{n}", "status": "success"} for n in range(49)],
                 2: [{"context": "qf-canary/gates: QF gate / review (pull_request)", "status": "pending"}]}

        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if "/commits/sha20/status?" in path:
                self.assertIn("limit=50", path)
                return 200, {"statuses": pages.get(int(path.rsplit("page=", 1)[1]), [])}
            return self._scoped_api([])(method, path, body)
        fake_api.pages = True
        rc, _, err, _ = self._run_main(["qf-canary/demo", "20", "x", "--scoped-required",
                                        "qf-canary=qf-canary/gates: QF gate / *"], fake_api)
        self.assertEqual(rc, 2)
        self.assertIn("required by a Scoped Workflow", err)
        self.assertEqual([p.rsplit("page=", 1)[1] for m, p, _ in self.calls if "/status?" in p], ["1", "2", "3"])

    def test_gitea_status_semantics(self):
        # Codex review: Gitea's merge check drops "(workflow_dispatch)" statuses and its globs take {a,b}.
        dispatch = {"context": GATE + "floor (workflow_dispatch)", "status": "failure"}
        green = {"context": "qf-canary/gates: QF gate / floor (pull_request)", "status": "success"}
        rc, out, _, _ = self._run_main(["qf-canary/demo", "20", "x", "--dry-run", "--scoped-required",
                                        "qf-canary=" + GATE + "{floor,review} (pull_request)"],
                                       self._scoped_api([dispatch, green]))
        self.assertEqual(rc, 0)
        self.assertTrue(break_glass._glob_match("ci/test", "ci/{lint,test}"))
        self.assertFalse(break_glass._glob_match("ci/build", "ci/{lint,test}"))

    def test_unreadable_statuses_only_block_when_something_needs_them(self):
        # Codex review: a protected-file-only merge (no required contexts, no scoped patterns) mustn't be
        # blocked by a status read it only needs for a warning.
        for rule, expected_rc in ((_sample_rule(status_check_contexts=["ci/test"]), 2),
                                  (_sample_rule(enable_status_check=False, status_check_contexts=[]), 0)):
            with self.subTest(expected_rc=expected_rc):
                def fake_api(method, path, body=None, rule=rule):
                    if "/status?" in path:
                        return 500, {}
                    if method == "GET" and path.endswith("/pulls/20"):
                        return 200, {"state": "open", "merged": False, "base": {"ref": "main"},
                                     "head": {"sha": "sha20"}}
                    if method == "GET" and path == "/api/v1/user":
                        return 200, {"login": "bill"}
                    if method == "GET" and path.endswith("/branch_protections"):
                        return 200, [rule]
                    raise AssertionError(f"Unexpected call: {method} {path}")
                fake_api.pages = True
                rc, _, err, _ = self._run_main(["bill/demo", "20", "x", "--dry-run"], fake_api)
                self.assertEqual(rc, expected_rc)
                self.assertIn("HTTP 500" if expected_rc else "statuses unread", err)

    def test_bad_env_entry_is_a_usage_error_before_any_call(self):
        with mock.patch.dict(os.environ, {"QF_SCOPED_REQUIRED": "no-equals-sign"}):
            rc, _, err, _ = self._run_main(["qf-canary/demo", "20", "x"], lambda m, p, b=None: self.fail(p))
        self.assertEqual(rc, 2)
        self.assertIn("QF_SCOPED_REQUIRED", err)

    def test_405_after_relax_names_the_scoped_workflow_cause(self):
        # Safety net: a scoped context the pre-check couldn't see (no status posted yet) still ends in 405.
        def merge_reply(method, path, body):
            if method == "POST" and path.endswith("/statuses/sha20"):
                return 201, {}
            if method == "PATCH" and "/branch_protections/" in path:
                return 200, {}
            if method == "POST" and path.endswith("/pulls/20/merge"):
                return 405, {"message": "Not all required status checks successful"}
            if method == "GET" and "/branch_protections/main" in path:
                return 200, _sample_rule(status_check_contexts=["ci/test"])
            if method == "GET" and path.endswith("/pulls/20"):
                return 200, {"state": "open", "merged": False}
            raise AssertionError(f"Unexpected call: {method} {path}")
        fake_api = self._scoped_api([{"context": "ci/test", "status": "pending"}], merge_reply)
        rc, _, err, _ = self._run_main(["qf-canary/demo", "20", "runner down"], fake_api)
        self.assertEqual(rc, 1)
        self.assertIn("required by a Scoped Workflow outside branch protection", err)

    def test_null_list_saved_equals_empty_list_restored(self):
        # Seen live on PR #471: the saved rule had null, Gitea returned [] after the restore.
        self.assertTrue(break_glass._values_equal(None, []))
        self.assertTrue(break_glass._values_equal([], None))
        self.assertFalse(break_glass._values_equal(None, ["ci/test"]))
        self.assertFalse(break_glass._values_equal(["ci/test"], []))
        self.assertFalse(break_glass._values_equal(None, ""))

    def test_null_saved_list_restores_ok_end_to_end(self):
        saved_rule = _sample_rule(enable_status_check=False, status_check_contexts=None)
        rules_calls = 0

        def fake_api(method, path, body=None):
            nonlocal rules_calls
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/13"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha13"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                rules_calls += 1
                return 200, [saved_rule if rules_calls == 1 else _sample_rule(enable_status_check=False,
                                                                              status_check_contexts=[])]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/13/merge"):
                return 200, {"merged": True}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, err, _ = self._run_main(["bill/demo", "13", "null list"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("RESTORED OK", err)

    def test_no_matching_rule_exits_2_no_post_or_patch(self):
        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/3"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha3"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [_sample_rule(rule_name="release")]
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, out, _, _ = self._run_main(["bill/demo", "3", "no rule"], fake_api)
        self.assertEqual(rc, 2)
        self.assertIn("no protection rule on main; merge normally", out)
        self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in self.calls))

    def test_closed_pr_exits_2_no_post_or_patch(self):
        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/4"):
                return 200, {"state": "closed", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha4"}}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, _, _ = self._run_main(["bill/demo", "4", "closed pr"], fake_api)
        self.assertEqual(rc, 2)
        self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in self.calls))

    def test_dry_run_no_post_or_patch(self):
        saved_rule = _sample_rule()

        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/8"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha8"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, out, _, _ = self._run_main(["bill/demo", "8", "dry run", "--dry-run"], fake_api)
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out)
        self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in self.calls))

    def test_restore_body_only_contains_keys_present_in_saved_rule(self):
        # Minimal saved rule with only a subset of RESTORE_KEYS plus unknown keys
        minimal_rule = {
            "rule_name": "main",
            "enable_status_check": True,
            "status_check_contexts": ["ci/test"],
            "protected_file_patterns": "*.md",
            "unknown_extra_key": 123,
        }

        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/11"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha11"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [minimal_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/11/merge"):
                return 200, {"merged": True}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, _, _ = self._run_main(["bill/demo", "11", "subset keys"], fake_api)
        self.assertEqual(rc, 0)
        restore_patch = [
            b for m, p, b in self.calls
            if m == "PATCH" and p.endswith("/branch_protections/main")
        ][1]
        self.assertEqual(
            set(restore_patch.keys()),
            {"enable_status_check", "status_check_contexts", "protected_file_patterns"},
        )
        self.assertNotIn("unknown_extra_key", restore_patch)
        self.assertNotIn("enable_push", restore_patch)

    def test_restore_body_includes_block_on_codeowner_reviews(self):
        saved_rule = {
            "rule_name": "main",
            "enable_status_check": True,
            "status_check_contexts": ["ci/test"],
            "block_on_codeowner_reviews": True,
        }

        def fake_api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/pulls/17"):
                return 200, {"state": "open", "merged": False, "base": {"ref": "main"}, "head": {"sha": "sha17"}}
            if method == "GET" and path == "/api/v1/user":
                return 200, {"login": "bill"}
            if method == "GET" and path.endswith("/branch_protections"):
                return 200, [saved_rule]
            if method == "POST" and "/statuses/" in path:
                return 201, {}
            if method == "PATCH" and path.endswith("/branch_protections/main"):
                return 200, {}
            if method == "POST" and path.endswith("/pulls/17/merge"):
                return 200, {"merged": True}
            raise AssertionError(f"Unexpected call: {method} {path}")

        rc, _, _, _ = self._run_main(["bill/demo", "17", "codeowner reviews"], fake_api)
        self.assertEqual(rc, 0)
        restore_patch = [
            b for m, p, b in self.calls
            if m == "PATCH" and p.endswith("/branch_protections/main")
        ][1]
        self.assertIs(restore_patch["block_on_codeowner_reviews"], True)

    def test_token_never_in_output_when_get_token_fails(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(break_glass, "get_token", side_effect=RuntimeError("git credential fill failed")),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            rc = break_glass.main(["bill/demo", "1", "reason"])
        self.assertEqual(rc, 2)
        self.assertNotIn(FAKE_TOKEN, stdout.getvalue())
        self.assertNotIn(FAKE_TOKEN, stderr.getvalue())

    def test_get_token_parses_git_credential_fill(self):
        fake_proc = subprocess.CompletedProcess(
            args=["git", "credential", "fill"],
            returncode=0,
            stdout=f"protocol=http\nhost=10.0.0.100:3000\nusername=bill\npassword={FAKE_TOKEN}\n",
            stderr="",
        )
        with mock.patch("subprocess.run", return_value=fake_proc) as mock_run:
            tok = break_glass.get_token("http://10.0.0.100:3000")
        self.assertEqual(tok, FAKE_TOKEN)
        self.assertEqual(break_glass._CRED_USER, "bill")
        self.assertEqual(
            mock_run.call_args.kwargs["input"],
            "protocol=http\nhost=10.0.0.100:3000\n\n",
        )

    def test_default_url_is_the_gitea_name_over_https(self):
        # FQDN switch 12-18: the default and the credential lookup it implies; GITEA_URL still overrides.
        self.assertEqual(break_glass.DEFAULT_GITEA_URL, "https://gitea.home.arpa")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GITEA_URL", None)
            self.assertEqual(break_glass.get_base_url(), "https://gitea.home.arpa")
        fake_proc = subprocess.CompletedProcess(
            args=["git", "credential", "fill"], returncode=0,
            stdout=f"protocol=https\nhost=gitea.home.arpa\nusername=bill\npassword={FAKE_TOKEN}\n", stderr="",
        )
        with mock.patch("subprocess.run", return_value=fake_proc) as mock_run:
            self.assertEqual(break_glass.get_token(break_glass.DEFAULT_GITEA_URL), FAKE_TOKEN)
        self.assertEqual(mock_run.call_args.kwargs["input"], "protocol=https\nhost=gitea.home.arpa\n\n")
        with mock.patch.dict(os.environ, {"GITEA_URL": "http://10.0.0.100:3000/"}):
            self.assertEqual(break_glass.get_base_url(), "http://10.0.0.100:3000")

    def test_api_helper_returns_status_on_http_error_and_raises_on_network_error(self):
        err_body = io.BytesIO(b'{"message": "not found"}')
        http_err = urllib.error.HTTPError(
            url="http://10.0.0.100:3000/api/v1/test",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=err_body,
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            status, parsed = break_glass.api("GET", "/api/v1/test")
        self.assertEqual(status, 404)
        self.assertEqual(parsed, {"message": "not found"})

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")):
            with self.assertRaises(urllib.error.URLError):
                break_glass.api("GET", "/api/v1/test")


if __name__ == "__main__":
    unittest.main()
