"""Offline unit tests for the break-glass audit."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import break_glass_audit


class BreakGlassAuditTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.output = self.directory / "report.json"
        self.records = self.directory / "records"
        self.records.mkdir()
        self.args = ["--owner", "bill", "--repos", "spore,Uncle-J-s-Refinery",
                     "--since", "2026-12-01", "--records", str(self.records),
                     "--json", str(self.output)]
        self.merged_at = "2026-12-01T12:00:00Z"

    def pr(self, number, **overrides):
        return {
            "number": number, "merged": True, "merged_at": self.merged_at,
            "merged_by": {"login": "merger"}, "base": {"ref": "main"},
            "head": {"sha": f"sha{number}"}, "changed_files": 1, **overrides,
        }

    def api(self, path):
        prefix = "/api/v1/repos/bill/"
        if path == prefix + "Uncle-J-s-Refinery/branch_protections":
            return []
        if path == prefix + "Uncle-J-s-Refinery/pulls?state=closed&limit=50&page=1":
            return []
        root = prefix + "spore"
        if path == root + "/branch_protections":
            return [
                {"rule_name": "release", "protected_file_patterns": "*"},
                {"branch_name": "main", "protected_file_patterns": "policy/*; *.lock",
                 "enable_status_check": True, "status_check_contexts": ["ci/test"]},
            ]
        if path == root + "/pulls?state=closed&limit=50&page=1":
            return [self.pr(1), self.pr(2), self.pr(3), self.pr(4),
                    self.pr(5, merged=False, merged_at=None),
                    self.pr(7, merged_at="2026-11-30T12:00:00Z")] + [
                        self.pr(number, merged=False, merged_at=None) for number in range(100, 144)
                    ]
        if path == root + "/pulls?state=closed&limit=50&page=2":
            return [self.pr(6)]
        if path == root + "/pulls?state=closed&limit=50&page=3":
            return []
        for number in (1, 2, 3, 4, 6):
            if path == root + f"/pulls/{number}/files?limit=50&page=1":
                return [{"filename": "uv.lock" if number == 1 else "ordinary.py"}]
            if path == root + f"/pulls/{number}/files?limit=50&page=2":
                return []
            if path == root + f"/commits/sha{number}/statuses?limit=50&page=1":
                created_at = "2026-12-01T12:00:01Z" if number == 2 else self.merged_at
                state_field = "status" if number == 4 else "state"
                return [{"context": "ci/test", state_field: "success", "created_at": created_at}]
            if path == root + f"/commits/sha{number}/statuses?limit=50&page=2":
                return []
        self.fail(f"Unexpected API request {path}")

    def test_flags_separately_and_skips_clean_old_and_unmerged(self):
        (self.records / "manual.json").write_text(json.dumps({"repo": "bill/spore", "pr": 3}))
        (self.records / "20261201T120000Z-bill-spore-6.json").write_text('{"rule_name": "main"}')
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = break_glass_audit.main(self.args, api=self.api)
        self.assertEqual(code, 0)
        records = json.loads(self.output.read_text())
        self.assertEqual([(record["pr"], record["flags"]) for record in records], [
            (1, ["protected_file"]), (2, ["missing_status"]), (3, ["break_glass_record"]),
            (6, ["break_glass_record"]),
        ])
        self.assertEqual(stdout.getvalue().splitlines(), [
            f"bill/spore#{record['pr']} merged {self.merged_at} by merger: {record['flags'][0]}"
            for record in records
        ] + ["4 flagged PR(s)"])

    def test_green_gate_on_changed_gate(self):
        endpoint = "/api/v1/repos/bill/spore"
        finding = ("green gate on a PR that changed the gate "
                   "(route B: the PR's own workflow judged it)")
        workflow = ".gitea/workflows/qf-gate-b.yml"
        context = "QF gate B / floor (pull_request)"
        cases = (
            (workflow, [("success", 0)], True),
            (workflow, [("success", -1), ("failure", 0)], False),
            ("src/x.py", [("success", 0)], False),
            (".quality/gates/check.sh", [("success", 0)], True),
            (workflow, [("success", 1)], False),
            (workflow, [("success", 0), ("failure", 0)], "ambiguous"),
        )
        for path, statuses, expected in cases:
            with self.subTest(path=path, statuses=statuses):
                responses = {
                    f"{endpoint}/branch_protections": [],
                    f"{endpoint}/pulls?state=closed&limit=50&page=1": [self.pr(1, changed_files=2)],
                    f"{endpoint}/pulls?state=closed&limit=50&page=2": [],
                    f"{endpoint}/pulls/1/files?limit=50&page=1": [{"filename": "README.md"}],
                    f"{endpoint}/pulls/1/files?limit=50&page=2": [{"filename": path}],
                    f"{endpoint}/pulls/1/files?limit=50&page=3": [],
                    f"{endpoint}/commits/sha1/statuses?limit=50&page=1": [
                        {"context": context, "status": state, "updated_at": self.merged_at,
                         "target_url": "https://gitea.example/actions/runs/5", "description": "Gate floor",
                         "created_at": {-1: "2026-12-01T11:59:59Z", 0: self.merged_at,
                                        1: "2026-12-01T12:00:01Z"}[offset]}
                        for state, offset in statuses
                    ],
                    f"{endpoint}/commits/sha1/statuses?limit=50&page=2": [],
                }
                args = self.args.copy()
                args[3] = "spore"
                for contexts, matches in (
                    ([], True), (["unrelated/*"], False), (["unrelated/*", "QF gate B / floor*"], True),
                ):
                    overrides = [part for glob in contexts for part in ("--gate-context", glob)]
                    with redirect_stdout(StringIO()):
                        self.assertEqual(break_glass_audit.main(args + overrides,
                                                               api=responses.__getitem__), 0)
                    entries = json.loads(self.output.read_text())
                    label = "workflow changed" if path == workflow else "judge bundle changed"
                    expected_flags = []
                    if expected and matches:
                        expected_flags = ([f"ambiguous_status: {context}"] if expected == "ambiguous"
                                          else [f"{finding}: {label}: {path}"])
                    self.assertEqual([flag for entry in entries for flag in entry["flags"]],
                                     expected_flags)

    def gate_change(self, files, *, changed_files=1, closed_total=None, extra_args=()):
        endpoint = "/api/v1/repos/bill/spore"
        responses = {
            f"{endpoint}/branch_protections": [],
            f"{endpoint}/pulls?state=closed&limit=50&page=1": [
                self.pr(1, changed_files=changed_files),
            ],
            f"{endpoint}/pulls/1": {"changed_files": 1},
            f"{endpoint}/pulls/1/files?limit=50&page=1": files,
            f"{endpoint}/commits/sha1/statuses?limit=50&page=1": [
                {"context": "custom / check", "status": "success", "created_at": self.merged_at,
                 "updated_at": self.merged_at, "target_url": "https://gitea.example/actions/runs/9",
                 "description": "Passed"},
            ],
        }
        headers = {}

        def api(path):
            headers.clear()
            if closed_total is not None and path == f"{endpoint}/pulls?state=closed&limit=50&page=1":
                headers["x-total-count"] = str(closed_total)
            return responses.get(path, []) if "page=2" in path else responses[path]

        config = self.directory / "contexts.txt"
        config.write_text("other/spore\tignored/*\nbill/spore\tunused/*\nbill/spore\tcustom / *\n")
        args = self.args.copy()
        args[3] = "spore"
        with redirect_stdout(StringIO()):
            code = break_glass_audit.main(
                args + ["--gate-contexts-file", str(config), *extra_args],
                api=api, response_headers=headers,
            )
        self.assertEqual(code, 0)
        return json.loads(self.output.read_text())

    def test_rename_evidence_uses_both_paths(self):
        for previous, current, label, evidence in (
            (".gitea/workflows/x.yml", "docs/x.yml", "workflow changed", ".gitea/workflows/x.yml"),
            ("docs/check.sh", ".quality/gates/check.sh", "judge bundle changed", ".quality/gates/check.sh"),
            (".gitea/CODEOWNERS", "docs/CODEOWNERS", "other .gitea path", ".gitea/CODEOWNERS"),
        ):
            with self.subTest(previous=previous, current=current):
                entry, = self.gate_change([{"previous_filename": previous, "filename": current}])
                finding, = entry["findings"]
                self.assertEqual(finding["kind"], "green-gate-change")
                self.assertIn(f"{label}: {evidence}", finding["message"])

    def test_incomplete_file_and_closed_pr_coverage(self):
        summary, entry = self.gate_change([{"filename": "docs/x.yml"}], changed_files=2, closed_total=3)
        self.assertIsNone(summary["pr"])
        self.assertEqual(summary["flags"], ["incomplete coverage: closed PR listing returned 1 of 3"])
        self.assertEqual(entry["pr"], 1)
        self.assertEqual(entry["flags"], ["incomplete coverage: changed-file listing returned 1 of 2"])

    def test_file_count_falls_back_to_pr_details(self):
        entry, = self.gate_change([], changed_files=None)
        self.assertEqual(entry["flags"], ["incomplete coverage: changed-file listing returned 0 of 1"])

    def test_explicit_ack_matches_repo_pr_head_and_kind(self):
        acks = self.directory / "acks.jsonl"
        key = {"repo": "bill/spore", "pr": 1, "head_sha": "sha1", "kind": "green-gate-change"}
        files = [{"filename": ".quality/gates/check.sh"}]
        for field, wrong in (("repo", "other/spore"), ("pr", 2), ("head_sha", "old"), ("kind", "raw_merge")):
            with self.subTest(field=field):
                acks.write_text(json.dumps({**key, field: wrong}) + "\n")
                entry, = self.gate_change(files, extra_args=("--acks", str(acks)))
                self.assertEqual(entry["acknowledged"], [])
                self.assertEqual(entry["findings"][0]["kind"], "green-gate-change")
        acks.write_text(json.dumps(key) + "\n")
        entry, = self.gate_change(files, changed_files=2, extra_args=("--acks", str(acks)))
        self.assertEqual([f["kind"] for f in entry["acknowledged"]], ["green-gate-change"])
        self.assertEqual([f["kind"] for f in entry["findings"]], ["incomplete coverage"])

    def test_approved_gate_change_requires_successful_break_glass_record_for_repo_and_pr(self):
        log = self.directory / "break-glass.log"
        record = {"repo": "bill/spore", "pr": 1, "head_sha": "logged-head",
                  "merge_result": {"merged": True}}
        files = [{"filename": ".quality/gates/check.sh"}]
        for wrong in ({"repo": "other/spore"}, {"pr": 2}, {"merge_result": {"merged": False}}):
            with self.subTest(wrong=wrong):
                log.write_text(json.dumps({**record, **wrong}) + "\n")
                entry, = self.gate_change(files)
                self.assertEqual(entry["acknowledged"], [])
        log.write_text(json.dumps(record) + "\n")
        entry, = self.gate_change(files)
        self.assertEqual(entry["flags"], [])
        finding, = entry["acknowledged"]
        self.assertEqual(finding["kind"], "approved-gate-change")
        self.assertIn("judge bundle changed", finding["message"])

    def status_flags(self, statuses, required=("ci/test",), scoped=(), page_size=10):
        endpoint = "/api/v1/repos/bill/spore"
        pages = [statuses[i:i + page_size] for i in range(0, len(statuses), page_size)]
        responses = {
            f"{endpoint}/commits/sha1/statuses?limit=50&page={page}": items
            for page, items in enumerate([*pages, []], 1)
        }
        return break_glass_audit.flags_for(
            responses.__getitem__, endpoint, self.pr(1),
            {"enable_status_check": True, "status_check_contexts": list(required)},
            break_glass_audit.timestamp(self.merged_at), set(), scoped,
        )

    def test_missing_status_when_required_check_succeeds_after_merge(self):
        self.assertEqual(self.status_flags([
            {"context": "ci/test", "state": "success", "created_at": "2026-12-01T12:00:01Z"},
        ]), ["missing_status"])

    def test_missing_status_when_required_context_is_absent(self):
        self.assertEqual(self.status_flags([
            {"context": "ci/lint", "state": "success", "created_at": "2026-12-01T11:59:59Z"},
        ]), ["missing_status"])

    def test_missing_status_when_one_of_two_required_contexts_is_absent(self):
        # Every required context needs its own success; one passing context doesn't cover the other.
        self.assertEqual(self.status_flags([
            {"context": "ci/test", "state": "success", "created_at": "2026-12-01T11:59:59Z"},
        ], required=("ci/test", "ci/lint")), ["missing_status"])

    def test_no_missing_status_when_required_check_succeeds_before_merge(self):
        self.assertEqual(self.status_flags([
            {"context": "ci/test", "state": "success", "created_at": "2026-12-01T11:59:59Z"},
        ]), [])

    def test_protected_file_glob_flags_only_matching_paths(self):
        endpoint = "/api/v1/repos/bill/spore"
        responses = {
            f"{endpoint}/pulls/1/files?limit=50&page=1": [
                {"filename": ".gitea/workflows/ci.yml"},
            ],
            f"{endpoint}/pulls/2/files?limit=50&page=1": [
                {"filename": ".gitea/workflows-backup/ci.yml"},
            ],
        }
        for number in (1, 2):
            responses[f"{endpoint}/pulls/{number}/files?limit=50&page=2"] = []
        rule = {"protected_file_patterns": ".gitea/workflows/**"}
        for number, expected in ((1, ["protected_file"]), (2, [])):
            with self.subTest(pr=number):
                self.assertEqual(break_glass_audit.flags_for(
                    responses.__getitem__, endpoint, self.pr(number), rule,
                    break_glass_audit.timestamp(self.merged_at), set(),
                ), expected)

    def test_malformed_record_json_exits_two(self):
        (self.records / "malformed.json").write_text('{"pr":', encoding="utf-8")
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = break_glass_audit.main(self.args, api=self.api)
        self.assertEqual(code, 2)
        self.assertEqual(stdout.getvalue(), "Audit failed: JSONDecodeError\n")
        self.assertFalse(self.output.exists())

    def test_api_error_exits_two_and_hides_exception_details(self):
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = break_glass_audit.main(self.args, api=Mock(side_effect=OSError("sensitive detail")))
        self.assertEqual(code, 2)
        self.assertEqual(stdout.getvalue(), "Audit failed: OSError\n")
        self.assertFalse(self.output.exists())

    def test_raw_merge_after_cutoff_without_marker_is_flagged(self):
        endpoint = "/api/v1/repos/bill/spore"
        after_cutoff = "2026-12-07T00:00:00Z"
        pr = self.pr(10, merged_at=after_cutoff, merge_commit_sha="merge10")
        responses = {
            f"{endpoint}/git/commits/merge10": {
                "commit": {"message": "Merge pull request 'Manual' (#10) from feat into main\n"}
            },
        }
        for merged_at in (after_cutoff, "2026-12-06T19:00:00-05:00"):
            with self.subTest(merged_at=merged_at):
                flags = break_glass_audit.flags_for(
                    responses.__getitem__, endpoint, {**pr, "merged_at": merged_at}, {},
                    break_glass_audit.timestamp(merged_at), set(),
                )
                self.assertEqual(flags, ["raw_merge"])

    def test_marked_merge_after_cutoff_is_not_flagged(self):
        endpoint = "/api/v1/repos/bill/spore"
        after_cutoff = "2026-12-07T00:00:00Z"
        pr = self.pr(11, merged_at=after_cutoff, merge_commit_sha="merge11")
        responses = {
            f"{endpoint}/git/commits/merge11": {
                "commit": {"message": "Merge pull request 'Auto' (#11) from feat into main\n\nMerged-by: gitea_pr.py\n"}
            },
        }
        flags = break_glass_audit.flags_for(
            responses.__getitem__, endpoint, pr, {},
            break_glass_audit.timestamp(after_cutoff), set(),
        )
        self.assertEqual(flags, [])

    def test_break_glass_marker_preserves_record_flag_without_raw_merge(self):
        endpoint = "/api/v1/repos/bill/spore"
        merged_at = "2026-12-07T00:00:00Z"
        pr = self.pr(13, merged_at=merged_at, merge_commit_sha="merge13")
        responses = {
            f"{endpoint}/git/commits/merge13": {
                "commit": {"message": "Break-glass merge\n\nMerged-by: break_glass.py\n"},
            },
        }
        flags = break_glass_audit.flags_for(
            responses.__getitem__, endpoint, pr, {},
            break_glass_audit.timestamp(merged_at), {13},
        )
        self.assertEqual(flags, ["break_glass_record"])

    def test_raw_merge_cutoff_is_a_timezone_aware_instant(self):
        self.assertEqual(break_glass_audit.RAW_MERGE_CUTOFF,
                         break_glass_audit.timestamp("2026-12-07T00:00:00Z"))

    def test_unmarked_merge_before_cutoff_is_not_flagged(self):
        endpoint = "/api/v1/repos/bill/spore"
        before_cutoff = "2026-12-06T23:59:59Z"
        pr = self.pr(12, merged_at=before_cutoff, merge_commit_sha="merge12")
        flags = break_glass_audit.flags_for(
            Mock(return_value={"commit": {"message": "Unmarked historical merge"}}),
            endpoint, pr, {}, break_glass_audit.timestamp(before_cutoff), set(),
        )
        self.assertEqual(flags, [])

    def test_unmarked_merger(self):
        for login, required, expected in (("qf-merger", [], []), ("qf-merger", ["ci"], ["missing_status"]),
                                          ("bill", [], ["raw_merge"])):
            with self.subTest(login=login, required=required):
                pr = self.pr(2, merged_by={"login": login}, merge_commit_sha="merge2")
                rule = {"enable_status_check": True, "status_check_contexts": required}
                def get(path):
                    return {"message": "Merge by qf-merger"} if path.endswith("/merge2") else []
                self.assertEqual(break_glass_audit.flags_for(
                    get, "/repo", pr, rule, break_glass_audit.RAW_MERGE_CUTOFF, set()), expected)

    def test_unmarked_merger_from_details(self):
        self.assertEqual(self.canary_audit(owner="bill", details={"login": "qf-merger"}), [])
        entry, = self.canary_audit(owner="bill", details={})
        self.assertIn("raw_merge", entry["flags"])

    def canary_audit(self, *, owner="qf-canary", success_at=None, bootstrap=False, details=None):
        self.merged_at = "2026-12-07T14:00:00Z"
        repo = "qf-a2-canary-gates"
        context = f"qf-canary/{repo}: QF gate / floor (pull_request)"
        glob = f"qf-canary/{repo}: QF gate / *"
        endpoint = f"/api/v1/repos/{owner}/{repo}"
        statuses = [{"context": context, "state": "failure", "created_at": "2026-12-07T13:59:58Z"}]
        if success_at:
            statuses.append({"context": context, "state": "success", "created_at": success_at})
        pr = self.pr(2, merge_commit_sha="merge2", changed_files=0)
        responses = {
            f"{endpoint}/branch_protections": [{"rule_name": "main", "status_check_contexts": []}],
            f"{endpoint}/pulls?state=closed&limit=50&page=1": [pr],
            f"{endpoint}/pulls?state=closed&limit=50&page=2": [],
            f"{endpoint}/pulls/2/files?limit=50&page=1": [],
            f"{endpoint}/git/commits/merge2": {
                "commit": {"message": "Merged-by: gate_bootstrap.py\nReason: Fix the gate"
                           if bootstrap else "Merged-by: gitea_pr.py"}
            },
        }
        if details is not None:
            pr["merged_by"] = None
            responses[f"{endpoint}/pulls/2"] = {"merged_by": details}
            responses[f"{endpoint}/git/commits/merge2"] = {"message": "Merge pull request"}
        if owner == "qf-canary":
            responses[f"{endpoint}/commits/sha2/statuses?limit=50&page=1"] = statuses
            responses[f"{endpoint}/commits/sha2/statuses?limit=50&page=2"] = []
        args = ["--owner", owner, "--repos", repo, "--since", "2026-12-07",
                "--records", str(self.records), "--json", str(self.output),
                "--scoped-required", f"qf-canary={glob}", "--scoped-required", "other-org=ignored/*"]
        with redirect_stdout(StringIO()):
            self.assertEqual(break_glass_audit.main(args, api=responses.__getitem__), 0)
        return json.loads(self.output.read_text())

    def test_scoped_glob_requires_success_by_merge_time(self):
        for success_at in (None, "2026-12-07T13:59:59Z", "2026-12-07T14:00:01Z"):
            with self.subTest(success_at=success_at):
                flagged = self.canary_audit(success_at=success_at)
                if success_at == "2026-12-07T13:59:59Z":
                    self.assertEqual(flagged, [])
                else:
                    entry, = flagged
                    self.assertEqual(entry["pr"], 2)
                    self.assertEqual(entry["flags"], [
                        "missing_status: qf-canary/qf-a2-canary-gates: QF gate / *",
                    ])

    def test_scoped_glob_uses_latest_status(self):
        for earlier, later in (("success", "failure"), ("failure", "success")):
            with self.subTest(later=later):
                self.assertEqual(self.status_flags([
                    {"context": "gate/floor", "state": earlier, "created_at": "2026-12-01T11:59:59Z"},
                    {"context": "gate/floor", "state": later, "created_at": self.merged_at},
                ], required=(), scoped=("gate/*",)), ["missing_status: gate/*"] if later == "failure" else [])

    def test_scoped_glob_requires_each_matching_context(self):
        self.assertEqual(self.status_flags([
            {"context": "gate/floor", "state": "success", "created_at": self.merged_at},
            {"context": "gate/lint", "state": "failure", "created_at": self.merged_at},
        ], required=(), scoped=("gate/*",)), ["missing_status: gate/*"])

    def test_scoped_glob_flags_conflicting_states_at_newest_timestamp(self):
        self.assertEqual(self.status_flags([
            {"context": "gate/floor", "state": "success", "created_at": self.merged_at},
            {"context": "gate/floor", "state": "failure", "created_at": "2026-12-01T07:00:00-05:00"},
        ], required=(), scoped=("gate/*",)), ["ambiguous_status: gate/floor"])

    def test_status_pagination_continues_past_capped_pages(self):
        statuses = [
            {"context": f"other/{i}", "state": "success", "created_at": self.merged_at}
            for i in range(20)
        ]
        statuses.append({"context": "gate/floor", "state": "success", "created_at": self.merged_at})
        self.assertEqual(self.status_flags(statuses, required=(), scoped=("gate/*",)), [])

    def test_scoped_glob_does_not_apply_to_other_owner(self):
        self.assertEqual(self.canary_audit(owner="other-owner"), [])

    def test_bootstrap_merge_marker_and_matching_record(self):
        entry, = self.canary_audit(bootstrap=True)
        self.assertIn("gate_bootstrap", entry["flags"])
        self.assertNotIn("raw_merge", entry["flags"])
        self.assertNotIn("break_glass_record", entry)
        record = {
            "kind": "gate-bootstrap", "owner": "qf-canary", "repo": "qf-a2-canary-gates",
            "pr": 2, "head": "sha2", "merged": True, "rule_restored": True, "reason": "Fix the gate",
        }
        (self.directory / "break-glass.log").write_text(
            json.dumps(record) + "\n" + json.dumps({**record, "head": "other-head"}) + "\n"
        )
        entry, = self.canary_audit(bootstrap=True)
        self.assertIn("break_glass_record", entry["flags"])
        self.assertEqual(entry["break_glass_record"], record)


if __name__ == "__main__":
    unittest.main()
