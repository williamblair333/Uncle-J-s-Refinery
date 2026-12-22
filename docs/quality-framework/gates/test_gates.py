"""Offline unit tests for the QF floor gates."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import re
import string
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from . import budget, common, fast_tests, leak_scan as secret_scan, run_all, waivers


class GiteaURLTests(unittest.TestCase):
    def test_url_precedence_and_normalization(self):
        env = {
            "GITEA_URL": "  https://explicit.example/  ",
            "GITEA_SERVER_URL": "https://gitea.example/",
            "GITHUB_SERVER_URL": "http://actions.example/",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(common.gitea_base_url(), "https://explicit.example")
            os.environ["GITEA_URL"] = "  "
            self.assertEqual(common.gitea_base_url(), "https://gitea.example")
            del os.environ["GITEA_SERVER_URL"]
            self.assertEqual(common.gitea_base_url(), "http://actions.example")

    def test_missing_url(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "^no Gitea URL: set GITEA_URL$"):
                common.gitea_base_url()

    def test_invalid_url(self):
        env = {
            "GITEA_URL": "ftp://gitea.example",
            "GITEA_SERVER_URL": "https://gitea.example",
        }
        with patch.dict(os.environ, env, clear=True):
            reason = "invalid Gitea URL in GITEA_URL: expected http or https"
            with self.assertRaisesRegex(ValueError, reason):
                common.gitea_base_url()

    def test_url_rejects_credentials(self):
        host = "gitea.example"
        password = "pw"
        for userinfo in ("user" + ":" + password, "user"):
            url = "https://" + userinfo + "@" + host
            with self.subTest(has_password=":" in userinfo):
                with patch.dict(os.environ, {"GITEA_URL": url}, clear=True):
                    with self.assertRaises(ValueError) as caught:
                        common.gitea_base_url()
                self.assertEqual(
                    str(caught.exception),
                    "invalid Gitea URL in GITEA_URL: "
                    "credentials in the URL are not allowed",
                )
                self.assertNotIn(password, str(caught.exception))

    def test_url_requires_host(self):
        for url in ("http://", "https://" + "/path"):
            with self.subTest(url=url):
                with patch.dict(os.environ, {"GITEA_SERVER_URL": url}, clear=True):
                    reason = "invalid Gitea URL in GITEA_SERVER_URL: no host"
                    with self.assertRaisesRegex(ValueError, reason):
                        common.gitea_base_url()

    def test_url_preserves_port_and_path(self):
        host = "gitea.example"
        port_url = "http://" + host + ":3000"
        path_url = "https://" + host + "/sub"
        for url, expected in ((port_url, port_url), (path_url + "/", path_url)):
            with self.subTest(url=url):
                with patch.dict(os.environ, {"GITEA_URL": url}, clear=True):
                    self.assertEqual(common.gitea_base_url(), expected)

    def test_gate_files_have_no_private_ipv4_literals(self):
        octet = rb"\.[0-9]{1,3}"
        prefixes = (rb"10" + octet, rb"172\.(?:1[6-9]|2[0-9]|3[01])", rb"192\.168")
        pattern = re.compile(
            rb"(?<![0-9.])(?:" + b"|".join(prefixes) + rb")" + octet * 2 + rb"(?![0-9])"
        )
        for path in Path(__file__).resolve().parent.rglob("*"):
            if path.is_file():
                self.assertIsNone(pattern.search(path.read_bytes()), str(path))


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

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def init_git(self):
        self.git("init", "--quiet")
        self.git("config", "user.name", "Gate tests")
        self.git("config", "user.email", "tests@example.invalid")

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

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
        self.init_git()

    def reviewed_head(self):
        return ["--head-sha", self.commit("Reviewed changes")]

    def reviewed_args(self):
        return self.args + self.reviewed_head()

    def prefetch_args(self, head):
        return ["--base-lock", str(self.base_lock), "--cache-dir", str(self.cache),
                "--repo-dir", str(self.repo), *head]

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
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--network-off"], runner=self.run),
                         (0, "PASS fast_tests: tests passed"))
        self.assertEqual(self.run.call_count, 1)
        self.assertIn(f"{self.base_wheels}:/wheels:ro", self.run.call_args.args[0])

    def test_image_from_config_with_cli_override(self):
        config = self.config.read_text()
        args = self.reviewed_args()
        for image in ("registry.example:5000/team/python:3.11-slim", "sha256:" + "a" * 64):
            with self.subTest(image=image):
                self.config.write_text(config + f'image = "{image}"\n')
                self.assertEqual(self.invoke(fast_tests.main, args[:6] + args[8:], runner=self.run)[0], 0)
                self.assertEqual(self.run.call_args.args[0][-4], image)
        self.assertEqual(self.invoke(fast_tests.main, args, runner=self.run)[0], 0)
        self.assertEqual(self.run.call_args.args[0][-4], "local:tests")

    def test_invalid_image_fails_before_sandbox(self):
        args = self.reviewed_args()
        for image in ("python:3.11 slim", "python;id", "python`id`", "--privileged", "sha256:123"):
            with self.subTest(image=image):
                invalid_args = args[:7] + [image] + args[8:]
                self.assertEqual(self.invoke(fast_tests.main, invalid_args, runner=self.run),
                                 (1, "FAIL fast_tests: ValueError"))
        self.config.write_text(self.config.read_text() + 'image = 42\n')
        self.assertEqual(self.invoke(fast_tests.main, args[:6] + args[8:], runner=self.run),
                         (1, "FAIL fast_tests: ValueError"))
        self.run.assert_not_called()

    def test_git_dir_hidden_from_sandbox(self):
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--network-off"], runner=self.run)[0], 0)
        self.assertIn("type=tmpfs,destination=/src/.git", self.run.call_args.args[0])

    def test_stream_sends_one_archive_without_host_mounts(self):
        (self.repo / "test.py").write_bytes(b"print(1)\n")
        (self.repo / "link.py").symlink_to("test.py")
        (self.base_wheels / "demo.whl").write_bytes(b"wheel")
        reviewed = self.reviewed_args()
        (self.repo / "test.py").write_bytes(b"unreviewed")
        (self.repo / "untracked").write_bytes(b"untracked")
        (self.repo / "link.py").unlink()
        (self.repo / "link.py").symlink_to("../private")
        self.lock.write_bytes(b"working-tree lock")
        self.commit("Different commit")
        (self.repo / "still-untracked").touch()
        captured = []

        def run(args, *, stdin, **kwargs):
            captured.append((args, stdin.read()))
            self.assertEqual(kwargs["timeout"], 120)
            return subprocess.CompletedProcess(args, 0, "")

        self.assertEqual(self.invoke(fast_tests.main, reviewed + ["--stream", "--network-off"], runner=run),
                         (0, "PASS fast_tests: tests passed"))
        (args, payload), = captured
        for flag in ("-v", "--volume", "--mount"):
            self.assertNotIn(flag, args)
        self.assertIn("-i", args)
        self.assertIn("--read-only", args)
        for flag, value in (
            ("--network", "none"), ("--pull", "never"), ("--cap-drop", "ALL"),
            ("--security-opt", "no-new-privileges"), ("--user", "65534:65534"),
            ("--pids-limit", "512"), ("--memory", "4g"), ("-e", "HOME=/tmp"),
        ):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertEqual([args[index + 1] for index, arg in enumerate(args) if arg == "--tmpfs"],
                         ["/work:exec,mode=1777", "/tmp:exec,mode=1777", "/in:exec,mode=1777"])
        self.assertTrue(args[-1].startswith("tar -x -C /in && "))
        self.assertIn("cp -R /in/src/. /work/", args[-1])
        self.assertIn("(cd / && python3 -I -m venv /tmp/gate-venv && ", args[-1])
        self.assertIn("/tmp/gate-venv/bin/python -I -m pip install --no-index --find-links /in/wheels", args[-1])
        self.assertIn("-r /in/gate-requirements.txt", args[-1])
        with tarfile.open(fileobj=BytesIO(payload)) as archive:
            self.assertEqual(set(archive.getnames()),
                             {"src", "src/test.py", "src/link.py", "src/uv.lock",
                              "wheels", "wheels/demo.whl", "gate-requirements.txt"})
            self.assertTrue(archive.getmember("src/link.py").issym())
            self.assertEqual(archive.extractfile("src/test.py").read(), b"print(1)\n")
            self.assertEqual(archive.extractfile("wheels/demo.whl").read(), b"wheel")
            self.assertEqual(archive.extractfile("gate-requirements.txt").read(),
                             f"demo==1.0 --hash=sha256:{'a' * 64}\n".encode())

    def test_stream_refuses_external_symlink(self):
        (self.root / "private").write_bytes(b"private content")
        for target in ("../private", str(self.root / "private"), "//private"):
            with self.subTest(target=target):
                link = self.repo / "escape"
                link.symlink_to(target)
                reviewed = self.reviewed_args()
                link.unlink()
                self.assertEqual(self.invoke(fast_tests.main, reviewed + ["--stream"], runner=self.run),
                                 (1, "FAIL fast_tests: symlink points outside the archived checkout: escape"))
        self.run.assert_not_called()

    def test_stream_refuses_symlink_escape_through_archived_link(self):
        (self.repo / "sub").mkdir()
        (self.repo / "sub" / "up").symlink_to("..")
        (self.repo / "escape").symlink_to("sub/up/../private")
        reviewed = self.reviewed_args()
        (self.repo / "sub" / "up").unlink()
        (self.repo / "sub" / "up").mkdir()

        self.assertEqual(self.invoke(fast_tests.main, reviewed + ["--stream"], runner=self.run),
                         (1, "FAIL fast_tests: symlink points outside the archived checkout: escape"))
        self.run.assert_not_called()

    def test_stream_requires_reviewed_head_even_without_lock(self):
        self.config.write_text('[fast_tests]\ncommand = "true"\ntimeout_min = 1\n')
        self.assertEqual(self.invoke(fast_tests.main, self.args + ["--stream"], runner=self.run),
                         (1, "FAIL fast_tests: --head-sha is required with --stream or a configured lockfile"))
        self.run.assert_not_called()

    def test_gate_and_prefetch_reject_invalid_reviewed_lock_objects(self):
        for kind in ("missing", "symlink", "tree", "oversized"):
            with self.subTest(kind=kind):
                if kind == "missing":
                    self.lock.unlink()
                elif kind == "symlink":
                    (self.repo / "regular.lock").write_text(self.base_contents)
                    self.lock.symlink_to("regular.lock")
                elif kind == "tree":
                    self.lock.unlink()
                    self.lock.mkdir()
                    (self.lock / "nested").touch()
                else:
                    (self.lock / "nested").unlink()
                    self.lock.rmdir()
                    self.lock.write_bytes(b"x" * (fast_tests.MAX_LOCK_BYTES + 1))
                head = self.reviewed_head()
                self.run.reset_mock()
                reason = ("reviewed lockfile exceeds 5 MiB: uv.lock" if kind == "oversized"
                          else "reviewed lockfile must be a regular git blob: uv.lock")
                expected = (1, f"FAIL fast_tests: {reason}")
                self.assertEqual(self.invoke(fast_tests.main, self.args + head, runner=self.run), expected)
                self.assertEqual(self.invoke(lambda args, **kw: fast_tests.main(["prefetch", *args], **kw),
                                             self.prefetch_args(head), runner=self.run), expected)
                self.run.assert_not_called()

    def test_python_resolution_markers_select_one_pin(self):
        pins = [
            ("2.19.15", "python_full_version < '3.12'"),
            ("2.21.6", "python_full_version == '3.12.*'"),
            ("2.22.0", "python_full_version >= '3.14' or python_full_version == '3.13.*'"),
        ]
        lock = self.package("unconditional") + "".join(
            self.package("ansible-core", version) + f'resolution-markers = ["{marker}"]\n'
            for version, marker in pins
        )
        for target, version in (("3.11", "2.19.15"), ("3.12", "2.21.6"),
                                ("3.13", "2.22.0"), ("3.14", "2.22.0")):
            with self.subTest(target=target):
                requirements = fast_tests.lock_requirements(lock.encode(), target)
                self.assertEqual([line.split()[0] for line in requirements.splitlines()],
                                 ["unconditional==1.0", f"ansible-core=={version}"])

    def test_marker_and_or_precedence(self):
        marker = ("python_full_version >= '3.12' and python_full_version < '3.14' "
                  "or python_version == '3.11.*'")
        self.assertTrue(fast_tests.marker_matches(marker, "3.11"))
        self.assertTrue(fast_tests.marker_matches(marker, "3.13"))
        self.assertFalse(fast_tests.marker_matches(marker, "3.14"))

    def test_unknown_marker_fails_closed(self):
        unknown = "sys_platform == 'linux'"
        with self.assertRaisesRegex(ValueError, "unsupported lock marker"):
            fast_tests.marker_matches(unknown, "3.11")
        # A preceding match must not hide an unsupported alternative.
        lock = self.package() + f"""resolution-markers = ["python_version == '3.11'", "{unknown}"]\n"""
        with self.assertRaisesRegex(ValueError, "unsupported lock marker"):
            fast_tests.lock_requirements(lock.encode(), "3.11")

    def test_sandbox_failure_drains_and_bounds_output(self):
        def sandbox(args, **kwargs):
            return fast_tests.run_sandbox(
                [sys.executable, "-c",
                 "import sys; print('discard me'); print('x' * (12 * 1024 * 1024)); "
                 "sys.stdout.flush(); print('final diagnostic', file=sys.stderr); sys.exit(7)"],
                **{**kwargs, "timeout": 5},
            )

        code, report = self.invoke(fast_tests.main, self.reviewed_args(), sandbox=sandbox)
        self.assertEqual(code, 1)
        prefix = "FAIL fast_tests: test sandbox exited 7: "
        self.assertTrue(report.startswith(prefix))
        self.assertTrue(report.endswith("final diagnostic"))
        self.assertNotIn("discard me", report)
        self.assertLessEqual(len(report.removeprefix(prefix).encode()), 2 * 1024 * 1024)

    def test_stream_without_lock_omits_wheels_and_git_metadata(self):
        self.config.write_text("[fast_tests]\ncommand = \"python -c 'print(1)'\"\ntimeout_min = 1\n")
        (self.repo / "uv.lock").unlink()

        def run(args, *, stdin, **kwargs):
            with tarfile.open(fileobj=BytesIO(stdin.read())) as archive:
                self.assertEqual(archive.getnames(), ["src", "gate-requirements.txt"])
                self.assertEqual(archive.extractfile("gate-requirements.txt").read(), b"")
            self.assertNotIn("venv", args[-1])
            return subprocess.CompletedProcess(args, 0, "")

        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--stream"], runner=run)[0], 0)

    def test_git_init_makes_a_fresh_repo_in_the_sandbox_only_when_configured(self):
        (self.repo / "uv.lock").unlink()
        scripts = []

        def run(args, *, stdin, **kwargs):
            stdin.read()
            scripts.append(args[-1])
            return subprocess.CompletedProcess(args, 0, "")

        for value, expect in (("true", True), ("false", False)):
            self.config.write_text(
                f"[fast_tests]\ncommand = \"git -C . rev-parse HEAD\"\ntimeout_min = 1\ngit_init = {value}\n")
            self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--stream"], runner=run)[0], 0)
            self.assertEqual("git init -q /work" in scripts[-1], expect)
        # The real .git is still never sent: the archive only has the tracked tree.
        self.config.write_text("[fast_tests]\ncommand = \"true\"\ntimeout_min = 1\ngit_init = \"yes\"\n")
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--stream"], runner=run),
                         (1, "FAIL fast_tests: ValueError"))

    def test_prefetch_populates_cache_from_base_only(self):
        self.base_wheels.rmdir()
        self.lock.write_text("invalid PR lock")
        self.target = "3.12"

        def run(args, **kwargs):
            result = self.command(args, **kwargs)
            (Path(args[-1]) / "demo.whl").write_bytes(b"wheel")
            return result

        args = ["prefetch", *self.config_args, "--base-lock", str(self.base_lock),
                "--cache-dir", str(self.cache), "--target-python", self.target]
        with redirect_stdout(StringIO()):
            self.assertEqual(fast_tests.main(args, runner=run), 0)
        self.assertEqual(self.requirements, f"demo==1.0 --hash=sha256:{'a' * 64}\n")
        self.assertEqual((self.base_wheels / "demo.whl").read_bytes(), b"wheel")
        self.lock.write_text(self.base_contents)
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--network-off"], runner=self.run)[0], 0)

    def test_changed_lock_requires_network(self):
        self.lock.write_bytes(b"new lock")
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args() + ["--network-off"], runner=self.run),
                         (1, "FAIL fast_tests: deps changed; run the prefetch stage with --repo-dir and --head-sha first"))
        self.run.assert_not_called()

    def test_prefetch_pr_lock_then_offline_gate_uses_it(self):
        # The trusted prefetch stage fetches the CHANGED PR lock's wheels (logged); the offline gate then uses that
        # cache and never downloads anything itself.
        pr_contents = self.package("demo", "2.0", hashes=("b",))
        self.lock.write_text(pr_contents)
        fetched = []

        def run(args, **kwargs):
            result = self.command(args, **kwargs)
            if "download" in args:
                fetched.append(args[-1])
                (Path(args[-1]) / "demo.whl").write_bytes(b"wheel")
            return result

        out = StringIO()
        head = self.reviewed_head()
        args = ["prefetch", *self.config_args, *self.prefetch_args(head)]
        self.lock.write_text("working-tree lock")
        with redirect_stdout(out):
            self.assertEqual(fast_tests.main(args, runner=run), 0)
        self.assertIn("prefetch pr: pip download exit 0", out.getvalue())
        pr_dir = self.cache / f"pr-{sha256(pr_contents.encode()).hexdigest()}"
        self.assertTrue((pr_dir / "demo.whl").is_file())
        calls = []

        def gate_run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "")

        self.assertEqual(self.invoke(fast_tests.main, self.args + head + ["--network-off"], runner=gate_run)[0], 0)
        self.assertFalse([c for c in calls if "download" in c], "the offline gate must not download")

    def test_prefetch_pr_lock_identical_to_base_fetches_once(self):
        self.lock.write_text(self.base_contents)
        downloads = []

        def run(args, **kwargs):
            result = self.command(args, **kwargs)
            downloads.append(args[-1])
            (Path(args[-1]) / "demo.whl").write_bytes(b"wheel")
            return result

        head = self.reviewed_head()
        args = ["prefetch", *self.config_args, *self.prefetch_args(head)]
        with redirect_stdout(StringIO()):
            self.assertEqual(fast_tests.main(args, runner=run), 0)
        self.assertLessEqual(len(downloads), 1)

    def test_changed_lock_fetches_hashed_wheels(self):
        self.lock.write_text(
            self.package(hashes=("a", "b")) + self.package("other", "2.0+local", hashes=("c",))
            + "".join(self.package(kind, source=f'{kind} = "."', hashes=())
                      for kind in ("virtual", "editable", "directory")),
            encoding="utf-8",
        )
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run)[0], 0)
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
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run)[0], 0)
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
                    self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run),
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
                self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run),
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
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run),
                         (1, "FAIL fast_tests: timed out after 2 min"))
        sandbox = self.run.call_args_list[0].args[0]
        self.assertEqual(self.run.call_args.args[0],
                         ["docker", "rm", "-f", sandbox[sandbox.index("--name") + 1]])

    def test_not_configured(self):
        self.config.write_text("")
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run),
                         (1, "NOT-CONFIGURED fast_tests: fast_tests not configured"))
        self.run.assert_not_called()

    def test_missing_base_cache(self):
        self.base_wheels.rmdir()
        self.assertEqual(self.invoke(fast_tests.main, self.reviewed_args(), runner=self.run),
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

    @staticmethod
    def random_token(length, alphabet=None, seed=7):
        # Built at runtime so this file carries no token-shaped literal.
        import random
        import string
        alphabet = alphabet or string.ascii_letters + string.digits
        rng = random.Random(seed)
        return "".join(rng.choice(alphabet) for _ in range(length))

    def findings(self, *lines):
        return [finding.split(" ", 1)[1] for finding in secret_scan.scan(self.diff("x.py", *lines))]

    @staticmethod
    def public_key():
        import base64
        blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
        return "ssh-ed25519 " + base64.b64encode(blob).decode()

    def test_openssh_public_key(self):
        self.assertEqual(self.findings(f'KEY = "{self.public_key()} example"'), [])

    def test_tokens_and_private_keys_still_found(self):
        token = self.random_token(32)
        for line in (f'KEY = "ssh-ed25519 {token}"',
                     f'KEY = "{self.public_key()} {token}"',
                     f'opts = "a=1,b={token}"'):
            with self.subTest(line=line):
                self.assertEqual(self.findings(line), ["high entropy"])
        self.assertIn("PEM private key header", self.findings("-----BEGIN " + "OPENSSH PRIVATE KEY-----"))

    def test_network_options(self):
        options = "user,net=192.0.2.0/24," + "model=virtio-net-pci," + "hostfwd=tcp:{host}:{port}-:22"
        self.assertEqual(self.findings(f'command[index:index + 2] = ["-nic", f"{options}"]'), [])
        self.assertEqual(self.findings(f'password = "{options}"'), ["high entropy"])

    def test_secrets_near_keys_and_options_still_found(self):
        # Independent review of q153 (2026-12-21): lines a looser first version missed. Built at run time so this
        # file passes the scanner.
        token = self.random_token(32)
        kind, blob = self.public_key().split(" ")
        hexes = "9f4e2a8c1b7d6e0f3a5c" + "8b2d4e6f1a9c3b7d5e2a"
        for line in (
            'DB = "host=prod-db.internal,port=5432,user=svc_billing,' + "pwd=r9X!vK2mQ7pL" + ',zN4wT8bY3cF6"',
            f'CFG = "env=Prod,host=hooks.acme.io,ver=2,hmac={hexes}"',
            f'CFG = "env=prod,retries=3,https://hooks.internal.example/v1/notify/{token}"',
            f'PUB = "{kind} {blob.rstrip("=")}{token}"',
            f'PUB = "{kind} {blob[:20]}{token}"',
            f'opts = "a=1,b=2,c={{{token}}}"',
        ):
            with self.subTest(line=line[:24]):
                self.assertEqual(self.findings(line), ["high entropy"])

    def test_prose_that_mentions_options_stays_prose(self):
        # Replay over spore's history (2026-12-21): STANDARDS.md evidence lines list settings inside a sentence.
        line = ('evidence: "none; settings to prove: Bootloader=grub-signed, ShimBootloader=signed, '
                'UnifiedKernelImages=none (docs/research-2026-11-29.md)"')
        self.assertEqual(self.findings(line), [])

    def test_prose_and_code_strings_are_not_entropy_findings(self):
        # Stage 1 false blocks 1 and 2 (2026-12-10, spore #53 job 7268, #54 job 7270): a quoted sentence or
        # f-string mixes enough distinct characters to pass 4.5 bits/char as a whole, though no word in it does.
        # Joined at runtime: written out whole, these lines would trip the older scanner that judges this file.
        for line in (" ".join(["echo", '"judge', "from", "base", "$BASE_SHA,", "bundle", "sha256", '$bundle"']),
                     " ".join(["return", "FAIL,", 'f"{files[0].name}:', "review", "lookup", "failed",
                               '({type(exc).__name__})"']),
                     " ".join(["(1,", 'f"FAIL', "waivers:", "lint.toml:", "review", "lookup", "failed",
                               '({type(error).__name__})"))']),
                     '    print(f"Step 6 PATCH /api/v1/repos/{owner}/{repo}/branch_protections/{base_ref}")'):
            with self.subTest(line=line):
                self.assertEqual(self.findings(line), [])

    def test_real_format_tokens_inside_prose_are_still_found(self):
        token = self.random_token(32)
        hex40 = self.random_token(40, "0123456789abcdef")
        jwt = ".".join(self.random_token(n, seed=n) for n in (36, 64, 43))
        pem = self.random_token(64, string.ascii_letters + string.digits + "+/")
        ghp = "ghp_" + self.random_token(36)
        akia = "AKIA" + self.random_token(16, "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        cases = {
            f'msg = "use {token} to log in"': "high entropy",
            f'msg = "the key ({token}) is set"': "high entropy",
            f"""msg = "the key '{token}', then go" """: "high entropy",
            f'log("Bearer {jwt} sent")': "high entropy",
            f'note = "line {pem} of the key"': "high entropy",
            f'note = "token: {hex40} here"': "Gitea/generic 40-hex token assigned to a token-like name",
            f'note = "Authorization: token {hex40}"': "Gitea token in an Authorization header",
            f'note = "push with {ghp} today"': "GitHub token",
            f'note = "id {akia} in prose"': "AWS access key ID",
            f'SAMPLE = "{token}"': "high entropy",
            f"key={token}": "high entropy",
        }
        for line, name in cases.items():
            with self.subTest(name=name, line=line[:30]):
                self.assertIn(name, self.findings(line))

    def test_punctuated_and_spaced_secrets_are_still_found(self):
        # Codex review: wrapper stripping must not shorten a 24-character secret below the minimum, and random
        # groups split by a space are scored whole, as before.
        import random
        distinct = "".join(random.Random(5).sample(string.ascii_letters + string.digits, 23))
        short = distinct[:22]
        hex32 = self.random_token(32, "0123456789abcdef", seed=17)
        groups = " ".join(distinct[i:i + 7] + mark for i, mark in zip(range(0, 21, 7), "#@&"))
        # agy review (2026-12-10): a short or hex token beside a credential word, random groups with spaces,
        # a password in a URL, and a token whose wrapper punctuation is part of it.
        for line in (f'pw = "{distinct}!"', f"pw={distinct}!", f'data = "{distinct}x\\nmore"',
                     f'phrase = "{groups} B1cyc$2"', f'h = "Authorization: Bearer {short}"',
                     f'h = "Basic {short}=="', f'h = "Authorization: Bearer {hex32}"',
                     "".join(['cmd = "psql postgres://', "admin:", short[:18], '@db.internal/app"']),
                     f'auth = "{distinct}:"', f'pw = "!{distinct[:22]}k9?"',
                     # Codex r2: a label outside the quotes, and one joined by an underscore.
                     "PASSWORD = " + '"' + " ".join(["Quartz", "Fjord", "Waxy", "Nymph", "6789#%&!@"]) + '"',
                     "creds = " + '"' + " ".join(["client_secret:", "Quartz", "Fjord", "Waxy", "Nymph", "67#%&!"]) + '"'):
            with self.subTest(line=line[:12]):
                self.assertIn("high entropy", self.findings(line))

    def test_fstring_replacement_fields_are_not_entropy_findings(self):
        # f29 (2026-12-12): spore's gate B blocked the vendored evidence_gate.py on this exact line.
        line = '            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")'
        self.assertEqual(self.findings(line), [])
        self.assertEqual(self.findings('msg = "{name}: {count} of {total} ({ratio:.1%}) in {elapsed:.2f} s"'), [])

    def test_secret_inside_braces_is_still_found(self):
        token = self.random_token(32)
        for line in (f'x = "{{{token}}}"', f'x = f"{{key}} = {token}"', f'x = "{{a}}{token}{{b}}"'):
            with self.subTest(line=line[:16]):
                self.assertEqual(self.findings(line), ["high entropy"])

    def test_random_values_are_found_whatever_the_alphabet(self):
        kinds = {"letters and digits": string.ascii_letters + string.digits,
                 "letters": string.ascii_letters,
                 "base32": string.ascii_uppercase + "234567",
                 "small letters and digits": string.ascii_lowercase + string.digits}
        for name, alphabet in kinds.items():
            for form in ('password = "{}"', "key={}", 'msg = "use {} to log in"', '{{"thing": "{}", "n": 1}}'):
                found = sum(bool(self.findings(form.format(self.random_token(32, alphabet, seed=seed))))
                            for seed in range(100))
                with self.subTest(kind=name, form=form):
                    self.assertGreaterEqual(found, 95)

    def test_ordinary_code_is_not_an_entropy_finding(self):
        # Real merged lines that the variety score alone took for secrets. Split at spaces and joined at run time,
        # so the older scanner that judges this file sees no whole line.
        for words in (
            ["assert", "_run(tmp_path,", "report)", "==", '"WARN', "remote-2:", "behind=9,", "unpushed=2,", 'dirty=1"'],
            ['LOG="${ANSWER_LOG:-', "${UJ_HOOK_LOG:-", '$DIR/../../state/hook-blocks.log}}"'],
            ['"HandleLid', "SwitchExternal", 'Power=ignore",'],
            ["ap", "=", "ArgumentParser(formatter_class=argparse.", "RawDescription", "HelpFormatter)"],
            ["default=${default:-", "${INSTALL_DEFAULT_", "PASSWORD:-}}"],
            ['assert mine == ["bill', "ALL=(ALL)", "NOPASSWD:", 'ALL",', '"%adm', "ALL=(ALL)", 'NOPASSWD:/usr/bin/true"]'],
            ["env.update(GITEA_TOKEN=" + '"",', "GIT_CONFIG_GLOBAL=str(gitconfig),", 'GIT_CONFIG_NOSYSTEM="1")'],
            ['r"^=== (?P<kind>START|DONE)', "(?P<id>[A-Z][A-Z0-9_]*)", '(?P<rest>.*?) ?"'],
            ['git show "$BASE_SHA:figures/', '$name/evidence.toml" >', '"../manifests/$name.toml"'],
        ):
            glue = "" if words[0].endswith((":-", "Lid")) else " "
            line = glue.join(words)
            with self.subTest(line=line[:30]):
                self.assertEqual(self.findings(line), [])

    def test_many_labels_in_one_line_stay_quick(self):
        import time
        for line in ('x = "' + " ".join(f"token=ab{number % 7}" for number in range(6000)) + '"',
                     ('{"token":"' + "a" * 24 + '"}') * 10000):
            started = time.monotonic()
            self.assertEqual(self.findings(line), [])
            self.assertLess(time.monotonic() - started, 3)

    def test_labels_and_symbol_passwords_from_review_are_found(self):
        # Independent review, 2026-12-22. Joined at run time so this file carries no password-shaped literal.
        words = ["Quartz!", "Velvet#", "Cipher$", "Fjord%", "Glyph&", "Waltz?"]
        phrase, solid = " ".join(words), "".join(words)
        small = solid.lower()
        for line in (f'password: str = "{phrase}"', f'password := "{phrase}"', f'password = b"{phrase}"',
                     f'os.environ["DB_PASSWORD"] = "{phrase}"', f'DB_PASSWORD_PROD = "{phrase}"',
                     f'c = "Driver=x;Uid=sa;Pwd={phrase}"', f'password = "${phrase}"',
                     f'password = "prod.{small}"', f'password = "k{{{small}}}"',
                     f'encryption_key = "{solid}"', f'APP_THING = "{solid}"',
                     'APP_KEY = "' + "".join(["obyk_qa7-^7hez!fm", "l)oxeibo%p!e@c&7i", "rv5*e%ju+nt&$6$f"]) + '"',
                     'encryption_key = "' + "".join(["Amber!9@", "Quartz#7$", "Velvet%4^", "Cipher&2*", "Fjord"]) + '"',
                     'vault_key = "' + " ".join(["Жёлтый", "Фьорд", "Кварц", "Шифр", "Шлюз", "Бюро",
                                                "Эхо", "Цикл", "Путь", "Глыба"]) + '"',
                     'master_key = "' + "".join(["Backflip", "Quartzite", "Jukebox", "Xylophone", "Wizards"]) + '"'):
            with self.subTest(line=line[:24]):
                self.assertEqual(self.findings(line), ["high entropy"])

    def test_word_passphrase_in_an_authorization_header_is_found(self):
        phrase = "-".join(["Quartzy", "Velvets", "Fjordin", "Glyphom", "417"])
        for line in (f'h = "Authorization: Bearer {phrase}"', f"curl -H 'Authorization: Basic {phrase}' $URL"):
            with self.subTest(line=line[:12]):
                self.assertEqual(self.findings(line), ["high entropy"])
        self.assertEqual(self.findings('h = f"Authorization: Bearer {read_token(CONFIG_PATH, kind)}"'), [])

    def test_code_that_fetches_a_secret_is_not_a_finding(self):
        # "~" stands for a space, so the older scanner that judges this file sees no whole line.
        for parts in (['"$(cat~~/.config', '/QFX/Bot-7.pass~|', '~head~-1)"'], ['"${MAIL_', 'FILE:-', '/run/Q7/xyz}"'],
                      ['os.environ.get(', '"QF_DRIFT_', 'VAULT_JKZ")'], ['"$HOME/.config', '/Bqz/vault-7.txt"'],
                      ['load_all(path,~', 'KIND_XYZ,~97)'], ['r"(?=[A-Z0-9~-]{0,9}', '\\d)(?:[A-Z]{1,3}-)?', '\\d{4,8}"']):
            value = "".join(parts).replace("~", " ")
            with self.subTest(value=value[:20]):
                self.assertEqual(self.findings("PASSWORD=" + value), [])

    def test_labelled_passphrase_is_found(self):
        phrase = " ".join(["quartz", "Fjord", "waxy", "Nymph", "6789#%"])
        for line in (f'PASSWORD = "{phrase}"', f'cfg = "client_secret: {phrase}"', f'{{"password": "{phrase}"}}'):
            with self.subTest(line=line[:14]):
                self.assertEqual(self.findings(line), ["high entropy"])

    def test_per_token_scoring_keeps_the_minimum_length(self):
        # 24 characters is still enough for a token on its own or inside prose; 23 never was (log2 23 < 4.53).
        import random
        token = "".join(random.Random(3).sample(string.ascii_letters + string.digits, 24))
        self.assertEqual(self.findings(f'x = "{token}"'), ["high entropy"])
        self.assertEqual(self.findings(f'x = "see {token} here"'), ["high entropy"])

    def test_existing_break_glass_fixtures_are_clean(self):
        fixture = Path(__file__).resolve().parents[1] / "test_break_glass.py"
        if not fixture.is_file():
            # f28: the fixture lives only in Refinery (docs/quality-framework/); a vendored copy of this test in a
            # consumer repo (.quality/gates/) has no such sibling, so the check can't run there.
            self.skipTest(f"Refinery-only fixture {fixture.name} absent: vendored copy in a consumer repo")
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
        self.init_git()
        (self.repo / "code.py").write_text("print(1)\n")
        self.covered = self.commit("Initial code")
        self.set_head(self.covered)

    def set_head(self, head):
        self.args[self.args.index("--head-sha") + 1] = head
        self.approval["commit_id"] = head

    def write_waiver(self, name="lint", head=None, expiry="2026-12-05"):
        head = self.covered if head is None else head
        (self.directory / f"{name}.toml").write_text(
            f'check = "{name}"\npr = 4\nhead_sha = "{head}"\nreason = "accepted"\n'
            f'approver = "bill"\nexpires = {expiry}\n', encoding="utf-8",
        )

    def test_valid_waiver_matches_exactly(self):
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        code, text = self.invoke(waivers.main, self.args, api=self.api)
        self.assertEqual(code, 0)
        self.assertIn("waived checks: lint", text)
        self.assertTrue(waivers.waived("lint"))
        self.assertFalse(waivers.waived("lint-extra"))

    def test_missing_url_fails_without_network(self):
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(common, "build_opener") as opener:
                code, reason = self.invoke(waivers.main, self.args)
        opener.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual(
            reason,
            "FAIL waivers: lint.toml: cannot verify bill approval: "
            "no Gitea URL: set GITEA_URL",
        )

    def test_invalid_url_reports_reason_without_network(self):
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        url = "https://" + "user" + ":" + "pw" + "@" + "gitea.example"
        with patch.dict(os.environ, {"GITHUB_SERVER_URL": url}, clear=True):
            with patch.object(common, "build_opener") as opener:
                code, reason = self.invoke(waivers.main, self.args)
        opener.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual(
            reason,
            "FAIL waivers: lint.toml: cannot verify bill approval: "
            "invalid Gitea URL in GITHUB_SERVER_URL: "
            "credentials in the URL are not allowed",
        )

    def test_expired_unused_waiver_invalidates_all_waivers(self):
        self.write_waiver()
        self.set_head(self.commit("Add valid waiver"))
        self.write_waiver("unused", expiry="2026-12-04")
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: unused.toml: waiver expired"))
        self.assertFalse(waivers.waived("lint"))
        self.api.assert_not_called()

    def test_code_change_after_covered_commit(self):
        self.write_waiver()
        self.commit("Add waiver")
        (self.repo / "code.py").write_text("print(2)\n")
        self.set_head(self.commit("Change code"))
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: lint.toml: changes after the waiver's commit: code.py"))

    def test_covered_commit_is_not_an_ancestor(self):
        (self.repo / "code.py").write_text("print(2)\n")
        unrelated = self.commit("Change on another branch")
        self.git("checkout", "--quiet", "--detach", self.covered)
        self.write_waiver(head=unrelated)
        self.set_head(self.commit("Add waiver"))
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: lint.toml: head_sha must be a strict ancestor of the current head"))

    def test_rejects_revision_name_and_short_sha(self):
        for covered in ("HEAD", self.covered[:12]):
            with self.subTest(covered=covered):
                self.write_waiver(head=covered)
                self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                                 (1, "FAIL waivers: lint.toml: head_sha must be a full 40-hex commit id"))
        self.api.assert_not_called()

    def test_rejects_equal_head(self):
        self.write_waiver(head=self.covered)
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: lint.toml: head_sha must be a strict ancestor of the current head"))
        self.api.assert_not_called()

    def test_rejects_empty_diff(self):
        self.write_waiver()
        covered = self.commit("Add waiver")
        self.set_head(self.commit("Same tree as covered commit"))
        self.write_waiver(head=covered)
        self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                         (1, "FAIL waivers: lint.toml: the waiver's commit must change only its own file"))
        self.api.assert_not_called()

    def test_other_user_or_older_approval(self):
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        for review in (dict(self.approval, user={"login": "someone"}),
                       dict(self.approval, commit_id=self.covered)):
            with self.subTest(review=review):
                self.api.return_value = [review]
                self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                                 (1, "FAIL waivers: lint.toml: no bill approval for this head"))

    def test_unreadable_reviews_fail_with_clear_reason(self):
        # A fork PR into a private repo: the job token gets 404 on every PR endpoint.
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        for code in (401, 403, 404):
            with self.subTest(code=code):
                self.api.side_effect = HTTPError("http://gitea/x", code, "denied", {}, None)
                self.assertEqual(
                    self.invoke(waivers.main, self.args, api=self.api),
                    (1, "FAIL waivers: lint.toml: cannot verify bill approval: job token can't read "
                        f"this PR's reviews (HTTP {code}; a fork PR into a private repo gets this); "
                        "push the branch to the base repo"))

    def test_other_lookup_errors_keep_generic_reason(self):
        self.write_waiver()
        self.set_head(self.commit("Add waiver"))
        for error in (HTTPError("http://gitea/x", 500, "boom", {}, None),
                      HTTPError("http://gitea/x", 302, "redirect refused", {}, None),
                      TimeoutError("slow")):
            with self.subTest(error=error):
                self.api.side_effect = error
                self.assertEqual(self.invoke(waivers.main, self.args, api=self.api),
                                 (1, "FAIL waivers: lint.toml: review lookup failed (%s)" % type(error).__name__))


class RunAllTests(GateTestCase):
    def setUp(self):
        super().setUp()
        self.config.write_text("[fast_tests]\ntimeout_min = 2\n")
        self.args = [
            "--repo-dir", str(self.repo), "--base-sha", "a" * 40, "--head-sha", "b" * 40,
            "--owner", "bill", "--repo", "spore", "--pr", "9", "--base-lock", str(self.root / "base.lock"),
            "--cache-dir", str(self.root / "cache"), "--started-at", "1000.25",
        ]
        self.responses = {}
        self.runner = Mock(side_effect=self.run_command)

    def run_command(self, command, **options):
        script = Path(command[2]).stem
        name = "secret_scan" if script == "leak_scan" else script
        key = script
        if "prefetch" in command:
            key = "prefetch"
        elif script == "waivers":
            key = "-" if command[-1] == "-" else f"waiver {command[-1]}"
        status, reason = self.responses.get(key, ("PASS", "ok"))
        if status == "timeout":
            raise subprocess.TimeoutExpired(command, options["timeout"])
        if status == "silent":
            return subprocess.CompletedProcess(command, 0, "", "ignored diagnostics")
        if status == "crash":
            return subprocess.CompletedProcess(command, -9, f"PASS {name}: {reason}\n")
        return subprocess.CompletedProcess(command, int(status != "PASS"), f"{status} {name}: {reason}\n")

    def run_driver(self):
        output = StringIO()
        with redirect_stdout(output):
            code = run_all.main(self.config_args + self.args, runner=self.runner, now=lambda: 1091.25)
        return code, output.getvalue()

    def test_all_pass_and_forward_trusted_inputs(self):
        (self.repo / "gates.toml").write_text("[fast_tests]\ntimeout_min = 999\n")
        self.assertEqual(self.run_driver()[0], 0)
        calls = self.runner.call_args_list
        commands = [call.args[0] for call in calls]
        self.assertEqual([Path(command[2]).stem for command in commands],
                         ["fast_tests", "fast_tests", "leak_scan", "budget", "waivers"])
        for command in commands:
            self.assertEqual(command[:2], ["python3", "-I"])
            self.assertEqual(command[command.index("--config") + 1], str(self.config))
        self.assertEqual(commands[0][3], "prefetch")
        self.assertNotIn("--network-off", commands[0])
        for command in commands[:2]:
            self.assertEqual(command[command.index("--head-sha") + 1], "b" * 40)
            self.assertEqual(command[command.index("--repo-dir") + 1], str(self.repo))
        self.assertEqual(commands[1][-2:], ["--stream", "--network-off"])
        self.assertEqual(commands[3][-4:], ["--elapsed-min", "1.5", "--repo", "bill/spore"])
        self.assertEqual(commands[4][-2:], ["--failing-check", "-"])
        self.assertEqual([call.kwargs["timeout"] for call in calls], [420, 420, 600, 600, 600])

    def test_fast_tests_failure_with_and_without_waiver(self):
        self.responses["fast_tests"] = ("FAIL", "tests failed")
        self.assertEqual(self.run_driver()[0], 1)
        self.assertEqual(self.runner.call_args.args[0][-2:], ["--failing-check", "fast_tests"])
        self.responses["-"] = ("PASS", "waived checks: fast_tests")
        self.responses["waiver fast_tests"] = ("PASS", "waived checks: fast_tests (failing check waived)")
        code, output = self.run_driver()
        self.assertEqual(code, 0)
        self.assertRegex(output, r"(?m)^fast_tests\s+FAIL\s+yes\s+tests failed$")

    def test_invalid_waiver_fails_even_when_other_checks_pass(self):
        self.responses["-"] = ("FAIL", "waiver expired")
        code, output = self.run_driver()
        self.assertEqual(code, 1)
        self.assertIn("waiver expired", output)
        self.assertEqual(self.runner.call_count, 5)

    def test_waiver_name_cannot_supply_the_waived_marker(self):
        reason = "waived checks: other (failing check waived)"
        self.responses["fast_tests"] = ("FAIL", "tests failed")
        self.responses["-"] = ("PASS", reason)
        self.responses["waiver fast_tests"] = ("PASS", reason)
        self.assertEqual(self.run_driver()[0], 1)

    def test_gates_fail_closed(self):
        for status, reason in (("timeout", "timed out"), ("silent", "missing gate status"),
                               ("crash", "inconsistent gate status"), ("NOT-CONFIGURED", "budget missing")):
            with self.subTest(status=status):
                self.responses["budget"] = (status, "budget missing")
                code, output = self.run_driver()
                self.assertEqual(code, 1)
                self.assertRegex(output, rf"(?m)^budget\s+FAIL\s+no\s+{reason}")

    def test_summary_redacts_secret_values_only(self):
        # Secret-looking variables are redacted; ordinary ones (and short values like SHLVL=1) are not, so a
        # reason such as "took 1.5 min" or a wheel-cache hash stays readable.
        env = {"GITEA_TOKEN": "test-token-value", "SOME_API_KEY": "key-value-123", "EXAMPLE": "example-env-value",
               "SHLVL": "1"}
        with patch.dict("os.environ", env):
            self.responses["budget"] = ("FAIL", "test-token-value / key-value-123 / example-env-value / took 1.5 min")
            code, output = self.run_driver()
        self.assertEqual(code, 1)
        self.assertIn("[redacted] / [redacted] / example-env-value / took 1.5 min", output)
        self.assertNotIn("test-token-value", output)
        self.assertNotIn("key-value-123", output)


if __name__ == "__main__":
    unittest.main()
