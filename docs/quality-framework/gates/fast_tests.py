"""Run fast tests without network access.

Use --stream when the Docker daemon cannot bind-mount the job's checkout.
Use prefetch with the base lock to populate the offline wheel cache.
"""

from collections import deque
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import re
from selectors import DefaultSelector, EVENT_READ
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic
import tomllib
from uuid import uuid4

if __package__:
    from .common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate


DEFAULT_IMAGE = "python:3.11-slim"
IMAGE_REFERENCE = re.compile(
    r"(?:[A-Za-z0-9][A-Za-z0-9.-]*(?::[0-9]+)?/)?"
    r"(?:[a-z0-9]+(?:[._-]+[a-z0-9]+)*/)*"
    r"[a-z0-9]+(?:[._-]+[a-z0-9]+)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?"
    r"(?:@sha256:[0-9a-fA-F]{64})?"
)
IMAGE_ID = re.compile(r"sha256:[0-9a-fA-F]{64}")
# The wheels are fetched on the host but installed in the sandbox image: fetch for the IMAGE's interpreter and
# platform, not the host's (manager review of #487: a cp313 host would fetch wheels a cp311 image can't install).
# [fast_tests] target_python ("3.11") overrides the version; the platform list fits python:*-slim on x86_64.
DEFAULT_TARGET_PYTHON = "3.11"
TARGET_PLATFORMS = ("manylinux2014_x86_64", "manylinux_2_17_x86_64", "manylinux_2_28_x86_64", "linux_x86_64", "any")


def target_args(version):
    if re.fullmatch(r"3\.\d{1,2}", version or "") is None:
        raise ValueError("Invalid fast_tests target_python")
    abi = "cp" + version.replace(".", "")
    args = ["--python-version", version, "--implementation", "cp", "--abi", abi, "--abi", "abi3", "--abi", "none"]
    for platform in TARGET_PLATFORMS:
        args += ["--platform", platform]
    return args
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
VERSION = r"[A-Za-z0-9][A-Za-z0-9.+!_-]*"
WHEEL_HASH = r"sha256:[0-9a-f]{64}"
PIN = re.compile(rf"{NAME}=={VERSION}( --hash={WHEEL_HASH})+")


def registry_requirements(contents):
    """Allow only hashed registry pins before passing PR-derived data to host pip."""
    if contents and any(not PIN.fullmatch(line) for line in contents.removesuffix("\n").split("\n")):
        raise ValueError("Expected pinned, hashed registry dependencies")
    return contents


_MARKER_TERM = re.compile(r"(python_full_version|python_version)\s*(<=|>=|==|!=|<|>)\s*'(\d+)\.(\d+)(\.\*)?'")


def marker_matches(marker, target):
    """Evaluate a uv resolution marker for a target Python "X.Y" (major.minor only; patch unknown).
    Supports python_full_version / python_version compared to 'X.Y' or 'X.Y.*', joined by `and` / `or`.
    Anything else raises ValueError: an unknown marker fails closed instead of guessing."""
    if not isinstance(marker, str):
        raise ValueError(f"unsupported lock marker: {marker}")
    have = tuple(int(part) for part in target.split("."))
    alternatives = []
    for alternative in re.split(r"\s+or\s+", marker.strip()):
        results = []
        for term in re.split(r"\s+and\s+", alternative.strip()):
            match = _MARKER_TERM.fullmatch(term.strip())
            if not match:
                raise ValueError(f"unsupported lock marker: {marker}")
            _, op, major, minor, _star = match.groups()
            want = (int(major), int(minor))
            # At major.minor level 'X.Y' and 'X.Y.*' compare the same way.
            results.append({"<": have < want, "<=": have <= want, ">": have > want, ">=": have >= want,
                            "==": have == want, "!=": have != want}[op])
        alternatives.append(all(results))
    return any(alternatives)


def lock_requirements(lock_bytes, target=None):
    """Build requirements using only registry wheel hashes from the lockfile. uv locks can hold several versions of
    one package, each for an environment (`resolution-markers`); with a target Python "X.Y", keep only the versions
    whose markers match it, so pip gets one pin per package."""
    pins = []
    for package in tomllib.loads(lock_bytes.decode("utf-8")).get("package", []):
        if target is not None and "resolution-markers" in package:
            markers = package["resolution-markers"]
            if not isinstance(markers, list):
                raise ValueError("resolution-markers must be a list")
            matches = [marker_matches(marker, target) for marker in markers]
            if not any(matches):
                continue
        source = package.get("source", {})
        if isinstance(source, dict) and len(source) == 1 and source.keys() & {"virtual", "editable", "directory"}:
            continue
        name = package.get("name")
        if not isinstance(name, str) or not re.fullmatch(NAME, name):
            raise ValueError("Invalid dependency name")
        wheels = package.get("wheels")
        if (not isinstance(source, dict) or source.keys() != {"registry"}
                or not isinstance(source["registry"], str) or not source["registry"]
                or not isinstance(wheels, list) or not wheels):
            raise ValueError(f"dependency {name} has no wheel / non-registry source; can't install offline safely")
        version = package.get("version")
        if not isinstance(version, str) or not re.fullmatch(VERSION, version):
            raise ValueError(f"Invalid version for dependency {name}")
        hashes = []
        for wheel in wheels:
            digest = wheel.get("hash") if isinstance(wheel, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(WHEEL_HASH, digest):
                raise ValueError(f"Invalid wheel hash for dependency {name}")
            hashes.append(f" --hash={digest}")
        pins.append(f"{name}=={version}{''.join(hashes)}\n")
    return "".join(pins)


def sandbox_env():
    env = {key: value for key, value in os.environ.items()
           if key != "GITEA_TOKEN" and not key.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    return env


def download_wheels(run, requirements, wheels, version, env):
    return run(
        ["python3", "-m", "pip", "download", "--isolated", "--only-binary=:all:", "--require-hashes",
         "--no-deps", *target_args(version), "-r", str(requirements), "-d", str(wheels)],
        cwd=requirements.parent, text=True, capture_output=True, env=env, timeout=1800,
    )


def _fetch_lock(run, lock_bytes, cache, prefix, version):
    """Download one lockfile's hashed, binary-only wheels into cache/<prefix>-<sha256 of the lock>, atomically.
    The pip log goes to stdout (the job output), so what was fetched is on record."""
    contents = registry_requirements(lock_requirements(lock_bytes, version))
    wheels = cache / f"{prefix}-{sha256(lock_bytes).hexdigest()}"
    if wheels.is_dir():
        print(f"prefetch {prefix}: cache {wheels.name} already present")
        return wheels, None
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as temp:
        work = Path(temp)
        requirements = work / "requirements.txt"
        requirements.write_text(contents, encoding="utf-8")
        pending = work / "wheels"
        pending.mkdir()
        downloaded = download_wheels(run, requirements, pending, version, sandbox_env())
        print(f"prefetch {prefix}: pip download exit {downloaded.returncode}")
        for line in ((downloaded.stdout or "") + (downloaded.stderr or "")).splitlines():
            print(f"prefetch {prefix}: {line}")
        if downloaded.returncode:
            return wheels, f"{prefix} wheel download failed (exit {downloaded.returncode})"
        try:
            pending.rename(wheels)
        except OSError:
            if not wheels.is_dir():
                raise
    return wheels, None


MAX_LOCK_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_BYTES = 2 * 1024 * 1024


def reviewed_git(repo, head):
    if not head or not re.fullmatch(r"[0-9a-fA-F]{40}", head):
        raise ValueError("--head-sha must be a full 40-hex commit id")
    git = ["git", "--no-replace-objects", "-C", str(repo)]
    kind = subprocess.run([*git, "cat-file", "-t", head], capture_output=True, timeout=30)
    if kind.returncode or kind.stdout != b"commit\n":
        raise ValueError("--head-sha must identify a commit in --repo-dir")
    return git


def read_pr_lock(git, head, lockfile):
    path = PurePosixPath(lockfile)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("Invalid lockfile path")
    entry = subprocess.run(
        [*git, "ls-tree", "-z", "--full-tree", head, "--", f":(literal){path}"],
        capture_output=True, timeout=30, check=True,
    ).stdout
    metadata, _, name = entry.partition(b"\t")
    fields = metadata.split()
    if (name != os.fsencode(str(path)) + b"\0" or len(fields) != 3
            or fields[0] not in (b"100644", b"100755") or fields[1] != b"blob"):
        raise ValueError(f"reviewed lockfile must be a regular git blob: {path}")

    # Git objects are immutable. Check the blob size before capturing its contents.
    spec = f"{head}:{path}"
    info = subprocess.run(
        [*git, "cat-file", "-z", "--batch-check=%(objecttype) %(objectsize)"],
        input=os.fsencode(spec) + b"\0", capture_output=True, timeout=30, check=True,
    )
    kind, size = info.stdout.rstrip(b"\n").split(b" ", 1)
    if kind != b"blob":
        raise ValueError(f"reviewed lockfile must be a regular git blob: {path}")
    if int(size) > MAX_LOCK_BYTES:
        raise ValueError(f"reviewed lockfile exceeds 5 MiB: {path}")
    return subprocess.run(
        [*git, "cat-file", "-p", spec], capture_output=True, timeout=30, check=True,
    ).stdout


def prefetch(argv, run):
    """The trusted fetch stage, run by the gate workflow BEFORE the offline sandbox: the base lock's wheels, and,
    when the reviewed commit's lockfile differs, the PR lock's wheels too (hash-pinned, binary-only, no sdists)."""
    parser = gate_parser()
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--repo-dir", type=Path)
    parser.add_argument("--head-sha")
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--target-python")
    args = parser.parse_args(argv)
    try:
        section = load_config(args.config).get("fast_tests", {})
        version = args.target_python if args.target_python is not None else section.get(
            "target_python", DEFAULT_TARGET_PYTHON,
        )
        target_args(version)
        if (args.repo_dir is None) != (args.head_sha is None):
            return FAIL, "prefetch requires --repo-dir and --head-sha together"
        cache = args.cache_dir.resolve()
        base_bytes = args.base_lock.read_bytes()
        pr_bytes = base_bytes
        if args.head_sha is not None:
            if not section.get("lockfile"):
                return FAIL, "fast_tests lockfile must be configured to prefetch the reviewed lock"
            git = reviewed_git(args.repo_dir, args.head_sha)
            pr_bytes = read_pr_lock(git, args.head_sha, section["lockfile"])
        wheels, error = _fetch_lock(run, base_bytes, cache, "base", version)
        if error:
            return FAIL, error
        ready = [wheels.name]
        if pr_bytes != base_bytes:
            pr_wheels, error = _fetch_lock(run, pr_bytes, cache, "pr", version)
            if error:
                return FAIL, error
            ready.append(pr_wheels.name)
    except subprocess.TimeoutExpired:
        return FAIL, "wheel download timed out"
    except (OSError, ValueError) as exc:
        return FAIL, str(exc)
    return PASS, "wheel cache ready: " + ", ".join(ready)


def validate_archive_links(archive):
    links = {PurePosixPath(member.name): member.linkname for member in archive if member.issym()}
    for link, target in links.items():
        resolved = list(link.parent.parts)
        pending = deque(PurePosixPath(target).parts)
        followed = 0
        while pending:
            part = pending.popleft()
            if part.startswith("/") or (part == ".." and len(resolved) <= 1):
                raise ValueError(f"symlink points outside the archived checkout: {link.relative_to('src')}")
            if part == "..":
                resolved.pop()
                continue
            resolved.append(part)
            nested = links.get(PurePosixPath(*resolved))
            if nested is not None:
                followed += 1
                if followed > 40:
                    raise ValueError(f"too many symlink hops in archived checkout: {link.relative_to('src')}")
                resolved.pop()
                pending.extendleft(reversed(PurePosixPath(nested).parts))


def write_archive(output, git, head, wheels, requirements):
    with (requirements.parent / "source.tar").open("w+b") as source:
        result = subprocess.run(
            [*git, "archive", "--format=tar", "--prefix=src/", head],
            stdout=source, stderr=subprocess.PIPE, timeout=120,
        )
        if result.returncode:
            raise ValueError("could not archive the reviewed commit")
        source.seek(0)
        with tarfile.open(fileobj=source) as checkout, tarfile.open(fileobj=output, mode="w|") as archive:
            validate_archive_links(checkout)
            for member in checkout:
                if member.isfile():
                    with checkout.extractfile(member) as content:
                        archive.addfile(member, content)
                else:
                    archive.addfile(member)
            if wheels is not None:
                archive.add(wheels, arcname="wheels", recursive=False)
                for wheel in sorted(wheels.glob("*.whl")):
                    if wheel.is_file() and not wheel.is_symlink():
                        archive.add(wheel, arcname=f"wheels/{wheel.name}")
            # The container checks for this last member before using the extracted tree.
            archive.add(requirements, arcname="gate-requirements.txt")


def run_sandbox(command, *, timeout, env, stdin=None):
    deadline = monotonic() + timeout
    tail = bytearray()
    with subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=env) as process, DefaultSelector() as selector:
        try:
            selector.register(process.stdout, EVENT_READ)
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(command, timeout)
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                tail.extend(chunk)
                del tail[:max(0, len(tail) - MAX_OUTPUT_BYTES)]
            code = process.wait(timeout=max(0, deadline - monotonic()))
        except BaseException:
            process.kill()
            raise
    return subprocess.CompletedProcess(command, code, tail.decode("utf-8", errors="replace"))


def evaluate(argv, run, sandbox):
    parser = gate_parser()
    parser.add_argument("--repo-dir", type=Path, required=True)
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--network-off", action="store_true")
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--head-sha")
    parser.add_argument("--image")
    args = parser.parse_args(argv)
    section = load_config(args.config).get("fast_tests")
    if section is None:
        return NOT_CONFIGURED, "fast_tests not configured"
    image = args.image if args.image is not None else section.get("image", DEFAULT_IMAGE)
    if (not isinstance(image, str)
            or (image.startswith("sha256:") and not IMAGE_ID.fullmatch(image))
            or not IMAGE_REFERENCE.fullmatch(image)):
        raise ValueError("Invalid fast_tests image")
    command, timeout = section["command"], section["timeout_min"]
    if not isinstance(command, str) or not command.strip() or type(timeout) is not int or timeout <= 0:
        raise ValueError("Invalid fast_tests command or timeout")

    repo = args.repo_dir.resolve()
    cache = args.cache_dir.resolve()
    lockfile = section.get("lockfile")
    try:
        if args.head_sha is None and (args.stream or lockfile is not None):
            return FAIL, "--head-sha is required with --stream or a configured lockfile"
        git = reviewed_git(repo, args.head_sha) if args.head_sha is not None else None
        pr_bytes = read_pr_lock(git, args.head_sha, lockfile) if lockfile is not None else None
    except ValueError as exc:
        return FAIL, str(exc)
    env = sandbox_env()
    with TemporaryDirectory() as temp:
        work = Path(temp)
        mounts = []
        requirements = work / "requirements.txt"
        source_dir = "/in/src" if args.stream else "/src"
        wheel_dir = "/in/wheels" if args.stream else "/wheels"
        requirements_file = "/in/gate-requirements.txt" if args.stream else "/tmp/gate-requirements.txt"
        script = ""
        if args.stream:
            requirements.touch()
            script = f"tar -x -C /in && test -f {requirements_file} && "
        script += f"cp -R {source_dir}/. /work/ && "
        # [fast_tests] git_init = true: some test suites need a git checkout (e.g. `git rev-parse HEAD` on the repo).
        # The real .git never enters the sandbox, so make a fresh one-commit repo of the streamed tree instead.
        git_init = section.get("git_init", False)
        if type(git_init) is not bool:
            raise ValueError("Invalid fast_tests git_init")
        if git_init:
            # /work is a root-owned tmpfs and the sandbox runs as 65534: mark it safe in the sandbox user's own
            # config (HOME=/tmp), so the tests' git calls work too.
            script += ("git config --global --add safe.directory /work && "
                       "git init -q /work && git -C /work add -A && git -C /work -c user.name=qf-gate "
                       "-c user.email=qf-gate@localhost commit -qm 'gate snapshot' && ")
        wheels = work
        if lockfile is not None:
            base_bytes = args.base_lock.read_bytes()
            changed = pr_bytes != base_bytes
            prefix = "pr" if changed else "base"
            wheels = cache / f"{prefix}-{sha256(pr_bytes).hexdigest()}"
            # The trusted prefetch stage can populate the PR wheel cache before the offline gate.
            if changed and args.network_off and not wheels.is_dir():
                return FAIL, "deps changed; run the prefetch stage with --repo-dir and --head-sha first"
            if not changed and not wheels.is_dir():
                return FAIL, "base wheel cache missing"

            try:
                contents = registry_requirements(lock_requirements(
                    pr_bytes, section.get("target_python", DEFAULT_TARGET_PYTHON)))
            except ValueError as exc:
                return FAIL, str(exc)
            requirements.write_text(contents, encoding="utf-8")
            if changed and not wheels.is_dir():
                wheels.mkdir(parents=True, exist_ok=True)
                downloaded = download_wheels(
                    run, requirements, wheels, section.get("target_python", DEFAULT_TARGET_PYTHON), env,
                )
                if downloaded.returncode:
                    return FAIL, f"wheel download failed (exit {downloaded.returncode})"

            mounts = ["-v", f"{requirements}:/tmp/gate-requirements.txt:ro"]
            # agy review 12-04: `python3 -m venv` run with cwd /work (the PR's files) imported a PR's own venv.py,
            # which could stub pip/pytest into the venv and fake a PASS. Isolated mode (-I: no cwd/script dir on
            # sys.path, no PYTHON* env) and cwd / for the setup steps.
            script += (
                "(cd / && python3 -I -m venv /tmp/gate-venv && "
                f"/tmp/gate-venv/bin/python -I -m pip install --no-index --find-links {wheel_dir} --require-hashes "
                f"--only-binary=:all: -r {requirements_file}) && "
                "export PATH=/tmp/gate-venv/bin:$PATH && "
            )

        if args.stream:
            inputs = ["-i", "--tmpfs", "/in:exec,mode=1777"]
        else:
            inputs = ["-v", f"{repo}:/src:ro"]
            # Hide .git directories, which may hold secrets. Docker cannot mount tmpfs over a worktree's .git file.
            if (repo / ".git").is_dir():
                inputs += ["--mount", "type=tmpfs,destination=/src/.git"]
            inputs += ["-v", f"{wheels}:/wheels:ro", *mounts]
        container = f"qf-fast-tests-{uuid4().hex}"
        docker = [
            "docker", "run", "--rm", "--name", container, "--network", "none", "--read-only", "--pull", "never",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
            "--pids-limit", "512", "--memory", "4g", "-e", "HOME=/tmp",
            "--tmpfs", "/work:exec,mode=1777", "--tmpfs", "/tmp:exec,mode=1777",
            *inputs, "-w", "/work", image,
            # The configured command is one unit: a ';' inside it can't run a clause after a failed setup step.
            "sh", "-c", script + "{ " + command + "\n}",
        ]
        if args.stream:
            try:
                with (work / "sandbox.tar").open("w+b") as stream:
                    write_archive(stream, git, args.head_sha, wheels if lockfile is not None else None, requirements)
            except subprocess.TimeoutExpired:
                return FAIL, "timed out archiving the reviewed commit"
            except ValueError as exc:
                return FAIL, str(exc)

        options = dict(timeout=timeout * 60, env=env)
        try:
            if args.stream:
                with (work / "sandbox.tar").open("rb") as stream:
                    result = sandbox(docker, stdin=stream, **options)
            else:
                result = sandbox(docker, **options)
        except subprocess.TimeoutExpired:
            # The Docker client can time out while its container is still running.
            try:
                run(["docker", "rm", "-f", container], timeout=10, capture_output=True, env=env)
            except (OSError, subprocess.SubprocessError):
                pass
            return FAIL, f"timed out after {timeout} min"
        except ValueError as exc:
            return FAIL, str(exc)
        if result.returncode == 0:
            return PASS, "tests passed"
        tail = " | ".join((result.stdout or "").splitlines()[-5:])
        # Keep the report bounded after decoding and joining lines, too.
        tail = tail.encode("utf-8")[-MAX_OUTPUT_BYTES:].decode("utf-8", errors="ignore")
        return FAIL, f"test sandbox exited {result.returncode}" + (f": {tail}" if tail else "")


def main(argv=None, runner=subprocess.run, sandbox=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "prefetch":
        return run_gate("fast_tests", lambda: prefetch(args[1:], runner))
    if sandbox is None:
        sandbox = run_sandbox if runner is subprocess.run else runner
    return run_gate("fast_tests", lambda: evaluate(args, runner, sandbox))


if __name__ == "__main__":
    raise SystemExit(main())
