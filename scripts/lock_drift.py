#!/usr/bin/env python3
"""Report stack venv drift from uv.lock using an exact sync dry run.

Every install path runs `uv sync --inexact`, which never removes a package that left the lock, so an orphan stays
in the venv for good and this check is where it shows up. For each unexpected package it says what still requires
it and what imports it, and prints the uninstall and undo commands as a hint. It never runs them: removing a package
from the shared venv is William's call.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib


REPO_ROOT = Path(__file__).resolve().parents[1]
NAME = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
# uv writes "name==version", or "name @ URL" for a package it still has to fetch from git, a file or a URL.
CHANGE = re.compile(rf"^\s*([+-])\s+({NAME})(?:==| @ )(\S+)", re.MULTILINE)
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


# Run inside the venv with a JSON list of distribution names: which files import each one's top-level modules. A
# static scan of `import x`, `from x`, `__import__('x')` and `import_module('x')` in .py and .pth files across
# site-packages and this repo; an import built from a variable isn't seen.
READ_IMPORTERS = r"""
import json, os, re, sys, sysconfig
from importlib.metadata import distribution, distributions

def norm(s):
    return re.sub(r"[-_.]+", "-", s).lower()

wanted, repo = json.loads(sys.argv[1]), sys.argv[2]
owner, tops = {}, {}
for dist in distributions():
    for f in dist.files or []:
        owner[str(dist.locate_file(f))] = dist.metadata["Name"]
for name in wanted:
    try:
        dist = distribution(name)
    except Exception:
        tops[name] = set()
        continue
    found = set()
    for f in dist.files or []:
        part = f.parts[0]
        if part.endswith((".dist-info", ".egg-info", ".pth")) or part in ("..", "__pycache__", "bin"):
            continue
        found.add(part[:-3] if part.endswith(".py") else part)
    tops[name] = {t for t in found if t.isidentifier()}

def matcher(names):
    alt = "|".join(map(re.escape, sorted(names)))
    return re.compile(r"^[ \t]*(?:import|from)[ \t]+(?:%s)\b|(?:__import__|import_module)\(\s*['\"](?:%s)\b"
                      % (alt, alt), re.M)

pattern = {n: matcher(t) for n, t in tops.items() if t}
roots = {sysconfig.get_paths()["purelib"], sysconfig.get_paths()["platlib"], repo}
hits = {n: set() for n in wanted}
for root in roots:
    for dirpath, dirnames, filenames in os.walk(root):
        if root == repo:
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if not fn.endswith((".py", ".pth")):
                continue
            path = os.path.join(dirpath, fn)
            try:
                text = open(path, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for n, rx in pattern.items():
                if not rx.search(text):
                    continue
                if path in owner:
                    who = owner[path]
                elif root == repo:
                    who = "repo:" + os.path.relpath(path, repo)
                else:
                    who = "unowned:" + os.path.relpath(path, root)
                if norm(who) != norm(n):
                    hits[n].add(who)
print(json.dumps({n: sorted(v) for n, v in hits.items()}))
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


def locked_version(name, source):
    """The version uv.lock has for a package uv names by its URL, with the start of its commit."""
    packages = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    versions = [p["version"] for p in packages if normalize(p["name"]) == name and "version" in p]
    commit = re.search(r"@([0-9a-f]{40})\b", source)
    return (versions[0] if versions else source) + (f" at {commit[1][:8]}" if commit else "")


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

    # The Langfuse SDK is locked in a group of its own. Hosts without tracing don't have it and shouldn't miss it.
    tracing = ["--group", "tracing"] if "langfuse" in map(normalize, metadata) else []
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(venv), UV_PYTHON_DOWNLOADS="never")
    result = run(
        [uv, "sync", "--locked", "--dry-run", "--color", "never", *tracing],
        cwd=REPO_ROOT,
        env=env,
    )
    removals, additions = {}, {}
    for sign, name, version in CHANGE.findall(result.stdout + "\n" + result.stderr):
        name = normalize(name)
        if name in allowed:  # an intentional extra, or reinstalled on purpose (pysqlite3 from vendored source)
            continue
        if ":" in version:
            version = locked_version(name, version)
        (additions if sign == "+" else removals)[name] = version
    # A locked package at another version shows as both a removal and an addition: report it once.
    differs = {name: (removals.pop(name), additions.pop(name)) for name in set(removals) & set(additions)}
    unexpected = [f"{name}=={version}" for name, version in sorted(removals.items())]
    missing = [f"{name}=={version}" for name, version in sorted(additions.items())]
    missing += [f"{name}=={venv_v} (lock has {lock_v})" for name, (venv_v, lock_v) in sorted(differs.items())]
    return unexpected, missing


def dependents(name, metadata):
    """(required_by, optional_for): installed distributions naming `name`, outright or only under an extra."""
    required, optional = set(), set()
    for owner, requirements in metadata.items():
        for requirement in requirements:
            spec, _, marker = requirement.partition(";")
            match = re.match(NAME, spec.strip())
            if match and normalize(match[0]) == name and normalize(owner) != name:
                (optional if EXTRA_MARKER.search(marker) else required).add(owner)
    return sorted(required), sorted(optional - required)


def describe_unexpected(venv, unexpected):
    """What still needs each unexpected package, and the commands to remove it and to put it back."""
    python = venv / "bin/python"
    if not python.is_file():
        python = venv / "Scripts/python.exe"
    metadata = json.loads(run([str(python), "-I", "-c", READ_METADATA]).stdout)
    names = [entry.split("==", 1)[0] for entry in unexpected]
    try:
        importers = json.loads(run([str(python), "-I", "-c", READ_IMPORTERS, json.dumps(names), str(REPO_ROOT)]).stdout)
    except (RuntimeError, ValueError) as error:
        importers = {name: None for name in names}
        print(f"lock-drift: import scan skipped ({error})", file=sys.stderr)
    details = []
    for entry in unexpected:
        name, version = entry.split("==", 1)
        required, optional = dependents(name, metadata)
        details.append({
            "package": name, "version": version, "required_by": required, "optional_for": optional,
            "imported_by": importers.get(name),
            "remove": f"uv pip uninstall --python {python} {name}",
            "undo": f"uv pip install --python {python} {name}=={version}",
        })
    return details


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

    describe = []
    if unexpected:
        try:
            describe = describe_unexpected(args.venv.absolute(), unexpected)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"lock-drift: could not describe unexpected packages ({error})", file=sys.stderr)

    if args.json:
        print(json.dumps({"unexpected": unexpected, "missing": missing, "unexpected_detail": describe}))
    elif unexpected or missing:
        details = []
        if unexpected:
            details.append("unexpected packages: " + ", ".join(unexpected))
        if missing:
            details.append("not as locked: " + ", ".join(missing))
        print("Lock drift — " + ". ".join(details))
        for item in describe:
            imported = item["imported_by"]
            print(f"  {item['package']}=={item['version']}: required by: {', '.join(item['required_by']) or 'none'}"
                  + (f" (optional extra of {', '.join(item['optional_for'])})" if item["optional_for"] else "")
                  + "; imported by: " + ("not checked" if imported is None else ", ".join(imported) or "none"))
            print(f"    remove it (William's call, not run here): {item['remove']}")
            print(f"    undo: {item['undo']}")
    else:
        print("Stack venv matches uv.lock (allowing documented extras).")
    return int(bool(unexpected or missing))


if __name__ == "__main__":
    raise SystemExit(main())
