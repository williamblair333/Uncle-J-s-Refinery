#!/usr/bin/env python3
"""Report stack venv drift from uv.lock using an exact sync dry run."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[1]
NAME = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
CHANGE = re.compile(rf"^\s*([+-])\s+({NAME})==(\S+)", re.MULTILINE)
EXTRA_MARKER = re.compile(r"""\bextra\s*(?:===?|in\b)|['"][^'"]+['"]\s*===?\s*extra\b""")
READ_METADATA = """
import json
from importlib.metadata import distributions

print(json.dumps({
    dist.metadata["Name"]: dist.requires or []
    for dist in distributions()
    if dist.metadata["Name"]
}))
"""


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def allowed_names(extras, metadata):
    requirements = {normalize(name): deps for name, deps in metadata.items()}
    allowed = set()
    pending = list(extras)
    while pending:
        name = pending.pop()
        if name in allowed:
            continue
        allowed.add(name)
        for requirement in requirements.get(name, []):
            spec, _, marker = requirement.partition(";")
            if EXTRA_MARKER.search(marker):
                continue
            match = re.match(NAME, spec.strip())
            if match:
                pending.append(normalize(match[0]))
    return allowed


TIMEOUT = float(os.environ.get("LOCK_DRIFT_TIMEOUT", "90"))  # health runs this: a stalled uv must not hang it


def run(command, **kwargs):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, **kwargs)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(command[0]).name} timed out after {TIMEOUT:g} s") from None
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"{Path(command[0]).name} exited {result.returncode}: {detail}")
    return result


def check_drift(venv, extras_file):
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv not found on PATH")

    python = venv / "bin/python"
    if not python.is_file():
        python = venv / "Scripts/python.exe"
    if not python.is_file():
        raise RuntimeError(f"venv Python not found in {venv}")

    extras = []
    for line in extras_file.read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip()
        if name:
            extras.append(normalize(name))
    metadata = json.loads(run([str(python), "-I", "-c", READ_METADATA]).stdout)
    allowed = allowed_names(extras, metadata)

    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(venv), UV_PYTHON_DOWNLOADS="never")
    result = run(
        [uv, "sync", "--locked", "--dry-run", "--color", "never"],
        cwd=REPO_ROOT,
        env=env,
    )
    removals, additions = {}, {}
    for sign, name, version in CHANGE.findall(result.stdout + "\n" + result.stderr):
        name = normalize(name)
        if name in allowed:  # an intentional extra, or reinstalled on purpose (pysqlite3 from vendored source)
            continue
        (additions if sign == "+" else removals)[name] = version
    # A locked package at another version shows as both a removal and an addition: report it once.
    differs = {name: (removals.pop(name), additions.pop(name)) for name in set(removals) & set(additions)}
    unexpected = [f"{name}=={version}" for name, version in sorted(removals.items())]
    missing = [f"{name}=={version}" for name, version in sorted(additions.items())]
    missing += [f"{name}=={venv_v} (lock has {lock_v})" for name, (venv_v, lock_v) in sorted(differs.items())]
    return unexpected, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=REPO_ROOT / ".venv")
    parser.add_argument("--extras", type=Path, default=REPO_ROOT / "config/venv-extras.txt")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        unexpected, missing = check_drift(args.venv.absolute(), args.extras)
    except (OSError, RuntimeError, ValueError) as error:
        if args.json:
            print(json.dumps({"error": str(error)}))
        else:
            print(f"lock-drift: {error}")
        return 2

    if args.json:
        print(json.dumps({"unexpected": unexpected, "missing": missing}))
    elif unexpected or missing:
        details = []
        if unexpected:
            details.append("unexpected packages: " + ", ".join(unexpected))
        if missing:
            details.append("not as locked: " + ", ".join(missing))
        print("Lock drift — " + ". ".join(details))
    else:
        print("Stack venv matches uv.lock (allowing documented extras).")
    return int(bool(unexpected or missing))


if __name__ == "__main__":
    raise SystemExit(main())
