"""Run fast tests without network access.

Use --stream when the Docker daemon cannot bind-mount the job's checkout.
Use prefetch with the base lock to populate the offline wheel cache.
"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import tomllib
from uuid import uuid4

if __package__:
    from .common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate
else:
    from common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate


DEFAULT_IMAGE = "python:3.11-slim"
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


def lock_requirements(lock_bytes):
    """Build requirements using only registry wheel hashes from the lockfile."""
    pins = []
    for package in tomllib.loads(lock_bytes.decode("utf-8")).get("package", []):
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
    contents = registry_requirements(lock_requirements(lock_bytes))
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


def prefetch(argv, run):
    """The trusted fetch stage, run by the gate workflow BEFORE the offline sandbox: the base lock's wheels, and,
    when the PR's lockfile differs (--pr-lock), the PR lock's wheels too (hash-pinned, binary-only, no sdists)."""
    parser = gate_parser()
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--pr-lock", type=Path)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--target-python")
    args = parser.parse_args(argv)
    try:
        section = load_config(args.config).get("fast_tests", {})
        version = args.target_python if args.target_python is not None else section.get(
            "target_python", DEFAULT_TARGET_PYTHON,
        )
        target_args(version)
        cache = args.cache_dir.resolve()
        base_bytes = args.base_lock.read_bytes()
        wheels, error = _fetch_lock(run, base_bytes, cache, "base", version)
        if error:
            return FAIL, error
        ready = [wheels.name]
        if args.pr_lock is not None:
            pr_bytes = args.pr_lock.read_bytes()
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


def write_archive(output, repo, wheels, requirements):
    def repo_filter(member):
        relative = Path(member.name).relative_to("src")
        if ".git" in relative.parts:
            return None
        if member.issym() and not (repo / relative).resolve().is_relative_to(repo):
            raise ValueError(f"symlink points outside the checkout: {relative}")
        return member

    with output, tarfile.open(fileobj=output, mode="w|") as archive:
        archive.add(repo, arcname="src", filter=repo_filter)
        if wheels is not None:
            archive.add(wheels, arcname="wheels", recursive=False)
            for wheel in sorted(wheels.glob("*.whl")):
                if wheel.is_file() and not wheel.is_symlink():
                    archive.add(wheel, arcname=f"wheels/{wheel.name}")
        # The container checks for this last member before using the extracted tree.
        archive.add(requirements, arcname="gate-requirements.txt")


def run_streamed(run, docker, repo, wheels, requirements, **kwargs):
    read_fd, write_fd = os.pipe()
    with ThreadPoolExecutor(max_workers=1) as executor:
        writer = executor.submit(write_archive, os.fdopen(write_fd, "wb"), repo, wheels, requirements)
        with os.fdopen(read_fd, "rb") as stream:
            result = run(docker, stdin=stream, **kwargs)
        try:
            writer.result()
        except BrokenPipeError:
            if result.returncode == 0:
                raise ValueError("sandbox closed stdin before receiving the archive") from None
        return result


def evaluate(argv, run):
    parser = gate_parser()
    parser.add_argument("--repo-dir", type=Path, required=True)
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--network-off", action="store_true")
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    args = parser.parse_args(argv)
    section = load_config(args.config).get("fast_tests")
    if section is None:
        return NOT_CONFIGURED, "fast_tests not configured"
    command, timeout = section["command"], section["timeout_min"]
    if not isinstance(command, str) or not command.strip() or type(timeout) is not int or timeout <= 0:
        raise ValueError("Invalid fast_tests command or timeout")

    repo = args.repo_dir.resolve()
    cache = args.cache_dir.resolve()
    lockfile = section.get("lockfile")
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
        wheels = work
        if lockfile is not None:
            relative_lock = Path(lockfile)
            pr_lock = (repo / relative_lock).resolve()
            if relative_lock.is_absolute() or not pr_lock.is_relative_to(repo):
                raise ValueError("Invalid lockfile path")
            base_bytes = args.base_lock.read_bytes()
            pr_bytes = pr_lock.read_bytes()
            changed = pr_bytes != base_bytes
            prefix = "pr" if changed else "base"
            wheels = cache / f"{prefix}-{sha256(pr_bytes).hexdigest()}"
            # A changed lockfile is fetched by the trusted prefetch stage (`prefetch --pr-lock`) before the gate;
            # with --network-off the gate only uses that cache and never downloads itself.
            if changed and args.network_off and not wheels.is_dir():
                return FAIL, "deps changed; run the prefetch stage with --pr-lock first"
            if not changed and not wheels.is_dir():
                return FAIL, "base wheel cache missing"

            try:
                contents = registry_requirements(lock_requirements(pr_bytes))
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
            *inputs, "-w", "/work", args.image,
            # The configured command is one unit: a ';' inside it can't run a clause after a failed setup step.
            "sh", "-c", script + "{ " + command + "\n}",
        ]
        try:
            options = dict(timeout=timeout * 60, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            if args.stream:
                result = run_streamed(run, docker, repo, wheels if lockfile is not None else None,
                                      requirements, **options)
            else:
                result = run(docker, **options)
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
        return FAIL, f"test sandbox exited {result.returncode}" + (f": {tail}" if tail else "")


def main(argv=None, runner=subprocess.run):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "prefetch":
        return run_gate("fast_tests", lambda: prefetch(args[1:], runner))
    return run_gate("fast_tests", lambda: evaluate(args, runner))


if __name__ == "__main__":
    raise SystemExit(main())
