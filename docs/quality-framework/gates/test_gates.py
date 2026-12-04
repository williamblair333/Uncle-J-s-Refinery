"""Offline unit tests for the QF floor gates."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from . import budget, fast_tests, leak_scan as secret_scan, waivers


class GateTestCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.config = self.root / "gates.toml"
        self.config.write_text("", encoding="utf-8")
        self.config_args = ["--config", str(self.config)]

    def invoke(self, main, args, **kwargs):
        output = StringIO()
        with redirect_stdout(output):
            code = main(self.config_args + args, **kwargs)
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        return code, output.getvalue().rstrip("\n")


class FastTests(GateTestCase):
    def setUp(self):
        super().setUp()
        self.config.write_text(
            '[fast_tests]\ncommand = "just test"\ntimeout_min = 2\nlockfile = "uv.lock"\n',
            encoding="utf-8",
        )
        self.lock = self.repo / "uv.lock"
        self.base_lock = self.root / "base.lock"
        self.base_contents = self.package()
        for path in (self.lock, self.base_lock):
            path.write_text(self.base_contents, encoding="utf-8")
        self.cache = self.root / "wheel-cache"
        self.base_wheels = self.cache / f"base-{sha256(self.base_contents.encode()).hexdigest()}"
        self.base_wheels.mkdir(parents=True)
        self.args = ["--repo-dir", str(self.repo), "--base-lock", str(self.base_lock),
                     "--cache-dir", str(self.cache), "--image", "local:tests"]
        self.run = Mock(side_effect=self.command)
        self.target = "3.11"

    @staticmethod
    def package(name="demo", version="1.0", source='registry = "https://pypi.org/simple"', hashes=("a",)):
        contents = f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ {source} }}\n'
        if not hashes:
            return contents + 'sdist = { url = "https://example.invalid/demo.tar.gz" }\n'
        wheels = ", ".join(
            f'{{ url = "https://example.invalid/{name}-{index}.whl", hash = "sha256:{digit * 64}" }}'
            for index, digit in enumerate(hashes)
        )
        return contents + f"wheels = [{wheels}]\n"

    def command(self, args, **kwargs):
        if args[0] == "docker":
            self.assertIn(f"{self.repo}:/src:ro", args)
            self.assertIn("--read-only", args)
            self.assertEqual(args[args.index("--network") + 1], "none")
            self.assertEqual(kwargs["timeout"], 120)
            self.assertIn("--no-index --find-links /wheels --require-hashes", args[-1])
            # agy review 12-04: the configured command runs as one braced unit after the setup steps; the venv is
            # built and pip run in isolated mode from /, so PR files in /work can't shadow venv/pip.
            self.assertTrue(args[-1].endswith("&& { just test\n}"))
            self.assertIn("(cd / && python3 -I -m venv /tmp/gate-venv && ", args[-1])
            self.assertIn("/tmp/gate-venv/bin/python -I -m pip install", args[-1])
            git_mount = "type=tmpfs,destination=/src/.git"
            self.assertEqual(git_mount in args, (self.repo / ".git").is_dir())
            # Hardening (review of #487): unprivileged, no caps, no privilege gain, bounded, tmpfs writable by 65534.
            self.assertEqual(args[args.index("--cap-drop") + 1], "ALL")
            self.assertEqual(args[args.index("--security-opt") + 1], "no-new-privileges")
            self.assertEqual(args[args.index("--user") + 1], "65534:65534")
            self.assertIn("--pids-limit", args)
            self.assertIn("--memory", args)
            self.assertIn("HOME=/tmp", args)
            self.assertIn("/work:exec,mode=1777", args)
            self.assertIn("/tmp:exec,mode=1777", args)
            return subprocess.CompletedProcess(args, 0, "hidden test output")
        self.assertEqual(args[:4], ["python3", "-m", "pip", "download"])
        # Wheels for the sandbox image's interpreter and platform, not the host's (review of #487).
        self.assertEqual(args[args.index("--python-version") + 1], self.target)
        self.assertEqual(args[args.index("--implementation") + 1], "cp")
        self.assertIn("cp" + self.target.replace(".", ""), args)
        self.assertIn("manylinux2014_x86_64", args)
        self.assertIn("any", args)
        self.assertIn("--isolated", args)
        self.assertEqual(kwargs["env"]["PIP_CONFIG_FILE"], "/dev/null")
        self.assertIn("--only-binary=:all:", args)
        self.assertIn("--require-hashes", args)
        self.assertIn("--no-deps", args)
        self.assertEqual(kwargs["timeout"], 1800)
        self.requirements = Path(args[args.index("-r") + 1]).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, "", "")

    def test_cached_wheels_pass_offline(self):
        self.assertEqual(self.invoke(fast_tests.main, self.args + ["--network-off"], runner=self.run),
                         (0, "PASS fast_tests: tests passed"))
        self.assertEqual(self.run.call_count, 1)
        self.assertIn(f"{self.base_wheels}:/wheels:ro", self.run.call_args.args[0])

    def test_git_dir_hidden_from_sandbox(self):
        (self.repo / ".git").mkdir()
        self.assertEqual(self.invoke(fast_tests.main, self.args + ["--network-off"], runner=self.run)[0], 0)
        self.assertIn("type=tmpfs,destination=/src/.git", self.run.call_args.args[0])

    def test_changed_lock_requires_network(self):
        self.lock.write_bytes(b"new lock")
        self.assertEqual(self.invoke(fast_tests.main, self.args + ["--network-off"], runner=self.run),
                         (1, "FAIL fast_tests: deps changed; needs network for the fetch stage"))
        self.run.assert_not_called()

    def test_changed_lock_fetches_hashed_wheels(self):
        self.lock.write_text(
            self.package(hashes=("a", "b")) + self.package("other", "2.0+local", hashes=("c",))
            + "".join(self.package(kind, source=f'{kind} = "."', hashes=())
                      for kind in ("virtual", "editable", "directory")),
            encoding="utf-8",
        )
        self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run)[0], 0)
        commands = [call.args[0] for call in self.run.call_args_list]
        self.assertNotIn("uv", [command[0] for command in commands])
        fetch, sandbox = commands
        wheels = self.cache / f"pr-{sha256(self.lock.read_bytes()).hexdigest()}"
        self.assertEqual(fetch[-1], str(wheels))
        self.assertIn(f"{wheels}:/wheels:ro", sandbox)
        self.assertEqual(self.requirements,
                         f"demo==1.0 --hash=sha256:{'a' * 64} --hash=sha256:{'b' * 64}\n"
                         f"other==2.0+local --hash=sha256:{'c' * 64}\n")

    def test_target_python_from_config_and_validated(self):
        self.lock.write_text(self.package(hashes=("a",)) + " ", encoding="utf-8")
        self.config.write_text(
            '[fast_tests]\ncommand = "just test"\ntimeout_min = 2\nlockfile = "uv.lock"\ntarget_python = "3.12"\n',
            encoding="utf-8",
        )
        self.target = "3.12"
        self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run)[0], 0)
        self.assertEqual(fast_tests.target_args("3.11")[:6], ["--python-version", "3.11", "--implementation", "cp",
                                                              "--abi", "cp311"])
        for bad in ("3", "3.11; rm -rf /", "--abi", ""):
            with self.assertRaises(ValueError):
                fast_tests.target_args(bad)

    def test_lock_rejects_sdist_and_non_registry_sources(self):
        for contents in (self.package(hashes=()),
                         self.package(source='git = "https://example.invalid/repo"'),
                         self.package(source='path = "../dependency"')):
            with self.subTest(contents=contents):
                self.lock.write_text(contents, encoding="utf-8")
                self.assertEqual(
                    self.invoke(fast_tests.main, self.args, runner=self.run),
                    (1, "FAIL fast_tests: dependency demo has no wheel / non-registry source; "
                        "can't install offline safely"),
                )
                self.run.assert_not_called()

    def test_lock_rejects_invalid_names_versions_and_hashes(self):
        for contents, reason in (
            (self.package("--no-binary"), "Invalid dependency name"),
            (self.package("-r"), "Invalid dependency name"),
            (self.package(version="-1"), "Invalid version for dependency demo"),
            (self.package(hashes=("A",)), "Invalid wheel hash for dependency demo"),
        ):
            with self.subTest(reason=reason, contents=contents):
                self.lock.write_text(contents, encoding="utf-8")
                self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run),
                                 (1, f"FAIL fast_tests: {reason}"))
                self.run.assert_not_called()

    def test_registry_requirements_rejects_options_missing_hash_and_markers(self):
        digest = f" --hash=sha256:{'a' * 64}"
        for line in (
            "--no-binary==x;,:all:" + digest,
            "--only-binary==x;,:none:" + digest,
            "--extra-index-url==x;https://evil.example/simple" + digest,
            "--find-links==x;/tmp" + digest,
            "-r==1.0" + digest,
            "pkg==1.0",
            "pkg==1.0; python_version<'3'" + digest,
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                fast_tests.registry_requirements(line + "\n")

    def test_timeout(self):
        self.run.side_effect = [subprocess.TimeoutExpired(["docker"], 120),
                                subprocess.CompletedProcess([], 0)]
        self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run),
                         (1, "FAIL fast_tests: timed out after 2 min"))
        sandbox = self.run.call_args_list[0].args[0]
        self.assertEqual(self.run.call_args.args[0],
                         ["docker", "rm", "-f", sandbox[sandbox.index("--name") + 1]])

    def test_not_configured(self):
        self.config.write_text("")
        self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run),
                         (1, "NOT-CONFIGURED fast_tests: fast_tests not configured"))
        self.run.assert_not_called()

    def test_missing_base_cache(self):
        self.base_wheels.rmdir()
        self.assertEqual(self.invoke(fast_tests.main, self.args, runner=self.run),
                         (1, "FAIL fast_tests: base wheel cache missing"))
        self.run.assert_not_called()


class SecretScanTests(GateTestCase):
    def run_diff(self, diff):
        run = Mock(return_value=subprocess.CompletedProcess([], 0, diff.encode()))
        return self.invoke(secret_scan.main, ["--repo-dir", str(self.repo),
                                             "--base-sha", "abcdef", "--head-sha", "123456"], runner=run)

    @staticmethod
    def diff(path, *lines):
        return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                f"@@ -0,0 +4,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))

    def test_finds_fake_keys_without_printing_them(self):
        aws = "AKIA" + "0123456789ABCDEF"
        github = "ghp_" + "a" * 36
        code, output = self.run_diff(self.diff("settings.txt", aws, github))
        self.assertEqual(code, 1)
        self.assertIn("2 finding(s)", output)
        self.assertIn("settings.txt:4 AWS access key ID", output)
        self.assertIn("settings.txt:5 GitHub token", output)
        self.assertNotIn(aws, output)
        self.assertNotIn(github, output)

    def test_finds_this_stacks_own_secret_kinds(self):
        # Fakes built at runtime so this file itself doesn't carry a matching literal.
        telegram = "1234567890:" + "A" * 20 + "b" * 15
        gitea = "Authorization: token " + "0123456789abcdef" * 2 + "01234567"
        code, output = self.run_diff(self.diff("notify.sh", f'TOKEN={telegram}', f"curl -H '{gitea}'"))
        self.assertEqual(code, 1)
        self.assertIn("notify.sh:4 Telegram bot token", output)
        self.assertIn("notify.sh:5 Gitea token in an Authorization header", output)
        self.assertNotIn(telegram, output)
        self.assertNotIn("0123456789abcdef", output)

    def test_clean_diff_skips_removed_secrets_and_binary_files(self):
        diff = ("diff --git a/demo b/demo\n--- a/demo\n+++ b/demo\n@@ -2 +2 @@\n"
                "-AKIA0123456789ABCDEF\n+ordinary text\n"
                "diff --git a/image b/image\nBinary files a/image and b/image differ\n")
        self.assertEqual(self.run_diff(diff), (0, "PASS secret_scan: no secrets found in added lines"))

    def test_allowlists_paths_and_regexes(self):
        self.config.write_text('[secret_scan]\npaths = ["fixtures/*"]\nregexes = ["known fixture"]\n')
        secret = "AKIA" + "0123456789ABCDEF"
        self.assertEqual(self.run_diff(self.diff("fixtures/key", secret)
                                      + self.diff("sample.txt", f"{secret} known fixture"))[0], 0)

    def test_entropy_and_exclusions(self):
        value = "yZ5kP9rn2Mq7Bc6W8Ud4Tx3Nh1JvAa0S"
        code, output = self.run_diff(self.diff("app.txt", f'SAMPLE = "{value}"'))
        self.assertEqual(code, 1)
        self.assertIn("app.txt:4 high entropy", output)
        self.assertNotIn(value, output)
        self.assertEqual(self.run_diff(self.diff("app.txt", f'URL = "https://example.test/{value}"',
                                                'hex = "1234567890abcdef1234567890abcdef"'))[0], 0)

    def test_existing_break_glass_fixtures_are_clean(self):
        fixture = Path(__file__).resolve().parents[1] / "test_break_glass.py"
        self.assertEqual(self.run_diff(self.diff("docs/quality-framework/test_break_glass.py",
                                                *fixture.read_text().splitlines()))[0], 0)


class BudgetTests(GateTestCase):
    def test_missing_budget(self):
        for repo, status in (("spore", "FAIL"), ("bill/spore", "FAIL"), ("other", "NOT-CONFIGURED")):
            with self.subTest(repo=repo):
                code, output = self.invoke(budget.main, ["--repo", repo, "--elapsed-min", "2"])
                self.assertEqual(code, 1)
                self.assertTrue(output.startswith(f"{status} budget: "))

    def test_budget_boundary(self):
        self.config.write_text("[budget]\nmax_min = 5\n")
        for elapsed, code in (("4.5", 0), ("5", 0), ("5.1", 1)):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.invoke(budget.main, ["--repo", "spore", "--elapsed-min", elapsed])[0], code)

    def test_config_error_fails_closed_with_exception_type(self):
        self.config.write_text("[")
        self.assertEqual(self.invoke(budget.main, ["--repo", "spore", "--elapsed-min", "2"]),
                         (1, "FAIL budget: TOMLDecodeError"))


class WaiverTests(GateTestCase):
    def setUp(self):
        super().setUp()
        self.directory = self.repo / ".quality" / "waivers"
        self.directory.mkdir(parents=True)
        self.args = ["--repo-dir", str(self.repo), "--owner", "bill", "--repo", "demo",
                     "--pr", "4", "--head-sha", "current", "--failing-check", "lint",
                     "--today", "2026-12-04"]
        self.approval = {"user": {"login": "bill"}, "state": "APPROVED", "commit_id": "current"}
        self.api = Mock(return_value=[self.approval])

    def write_waiver(self, name="lint", head="current", expiry="2026-12-05"):
        (self.directory / f"{name}.toml").write_text(
            f'check = "{name}"\npr = 4\nhead_sha = "{head}"\nreason = "accepted"\n'
            f'approver = "bill"\nexpires = {expiry}\n', encoding="utf-8",
        )

    def test_valid_waiver_matches_exactly(self):
        self.write_waiver()
        code, text = self.invoke(waivers.main, self.args, api=self.api)
        self.assertEqual(code, 0)
        self.assertIn("waived checks: lint", text)
        self.assertTrue(waivers.waived("lint"))
        self.assertFalse(waivers.waived("lint-extra"))

    def test_expired_unused_waiver_invalidates_all_waivers(self):
        self.write_waiver()
        self.write_waiver("unused", expiry="2026-12-04")
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: unused.toml: waiver expired"))
        self.assertFalse(waivers.waived("lint"))
        self.api.assert_not_called()

    def test_wrong_head(self):
        self.write_waiver(head="old")
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: lint.toml: head_sha does not match"))

    def test_other_user_or_older_approval(self):
        self.write_waiver()
        for review in (dict(self.approval, user={"login": "someone"}), dict(self.approval, commit_id="old")):
            with self.subTest(review=review):
                self.api.return_value = [review]
                self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                                 (1, "FAIL waivers: lint.toml: no bill approval for this head"))


if __name__ == "__main__":
    unittest.main()
