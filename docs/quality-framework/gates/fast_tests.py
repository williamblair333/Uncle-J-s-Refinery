"""Fetch hashed wheels when needed and run the fast tests without network access."""

from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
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


def evaluate(argv, run):
    parser = gate_parser()
    parser.add_argument("--repo-dir", type=Path, required=True)
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--network-off", action="store_true")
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
    env = {key: value for key, value in os.environ.items()
           if key != "GITEA_TOKEN" and not key.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    with TemporaryDirectory() as temp:
        work = Path(temp)
        mounts = []
        script = "cp -R /src/. /work/ && "
        wheels = work
        if lockfile is not None:
            relative_lock = Path(lockfile)
            pr_lock = (repo / relative_lock).resolve()
            if relative_lock.is_absolute() or not pr_lock.is_relative_to(repo):
                raise ValueError("Invalid lockfile path")
            base_bytes = args.base_lock.read_bytes()
            pr_bytes = pr_lock.read_bytes()
            changed = pr_bytes != base_bytes
            if changed and args.network_off:
                return FAIL, "deps changed; needs network for the fetch stage"

            prefix = "pr" if changed else "base"
            wheels = cache / f"{prefix}-{sha256(pr_bytes).hexdigest()}"
            if not changed and not wheels.is_dir():
                return FAIL, "base wheel cache missing"

            requirements = work / "requirements.txt"
            try:
                contents = registry_requirements(lock_requirements(pr_bytes))
            except ValueError as exc:
                return FAIL, str(exc)
            requirements.write_text(contents, encoding="utf-8")
            if changed:
                wheels.mkdir(parents=True, exist_ok=True)
                downloaded = run(
                    ["python3", "-m", "pip", "download", "--isolated", "--only-binary=:all:", "--require-hashes",
                     "--no-deps", *target_args(section.get("target_python", DEFAULT_TARGET_PYTHON)),
                     "-r", str(requirements), "-d", str(wheels)],
                    cwd=work, text=True, capture_output=True, env=env, timeout=1800,   # agy 12-04: no unbounded fetch
                )
                if downloaded.returncode:
                    return FAIL, f"wheel download failed (exit {downloaded.returncode})"

            mounts = ["-v", f"{requirements}:/tmp/gate-requirements.txt:ro"]
            # agy review 12-04: `python3 -m venv` run with cwd /work (the PR's files) imported a PR's own venv.py,
            # which could stub pip/pytest into the venv and fake a PASS. Isolated mode (-I: no cwd/script dir on
            # sys.path, no PYTHON* env) and cwd / for the setup steps.
            script += (
                "(cd / && python3 -I -m venv /tmp/gate-venv && "
                "/tmp/gate-venv/bin/python -I -m pip install --no-index --find-links /wheels --require-hashes "
                "--only-binary=:all: -r /tmp/gate-requirements.txt) && "
                "export PATH=/tmp/gate-venv/bin:$PATH && "
            )

        container = f"qf-fast-tests-{uuid4().hex}"
        docker = [
            "docker", "run", "--rm", "--name", container, "--network", "none", "--read-only", "--pull", "never",
            # Hardening (manager review of #487): unprivileged user, no capabilities, no privilege gain, bounded
            # processes and memory; the tmpfs mounts are world-writable so uid 65534 can build its venv there.
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
            "--pids-limit", "512", "--memory", "4g", "-e", "HOME=/tmp",
            "--tmpfs", "/work:exec,mode=1777", "--tmpfs", "/tmp:exec,mode=1777", "-v", f"{repo}:/src:ro",
            # agy review 12-04: hide the checkout's .git (remote URLs or credentials in .git/config could leak
            # through the failure tail); an empty tmpfs over it inside the read-only bind. A worktree's .git is a
            # one-line gitdir file (no secrets), and a tmpfs can't be mounted over a file, so only a directory.
            *(["--mount", "type=tmpfs,destination=/src/.git"] if (repo / ".git").is_dir() else []),
            "-v", f"{wheels}:/wheels:ro", *mounts, "-w", "/work", args.image,
            # The configured command is one unit: a ';' inside it can't run a clause after a failed setup step.
            "sh", "-c", script + "{ " + command + "\n}",
        ]
        try:
            result = run(docker, timeout=timeout * 60, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        except subprocess.TimeoutExpired:
            # The Docker client can time out while its container is still running.
            try:
                run(["docker", "rm", "-f", container], timeout=10, capture_output=True, env=env)
            except (OSError, subprocess.SubprocessError):
                pass
            return FAIL, f"timed out after {timeout} min"
        if result.returncode == 0:
            return PASS, "tests passed"
        tail = " | ".join((result.stdout or "").splitlines()[-5:])
        return FAIL, f"test sandbox exited {result.returncode}" + (f": {tail}" if tail else "")


def main(argv=None, runner=subprocess.run):
    return run_gate("fast_tests", lambda: evaluate(argv, runner))


if __name__ == "__main__":
    raise SystemExit(main())
