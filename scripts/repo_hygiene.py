"""Report repository hygiene using local files and the Git index."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from functools import cached_property


def result(status, reason):
    return {"result": status, "reason": " ".join(str(reason).splitlines())}


def passed(reason):
    return result("pass", reason)


def failed(reason):
    return result("fail", reason)


class Repo:
    """Share file listings and lazy Git metadata between independent checks."""

    def __init__(self, path):
        self.path = path
        self.files = {p.name: p for p in sorted(path.iterdir()) if p.is_file()}
        self.readmes = [p for n, p in self.files.items()
                        if n.lower().split(".")[0] == "readme"]
        self.justfiles = [self.files[n] for n in ("justfile", "Justfile") if n in self.files]

    @cached_property
    def tracked(self):
        proc = subprocess.run(["git", "ls-files", "-z"], cwd=self.path, capture_output=True)
        if proc.returncode:
            raise OSError(f"git ls-files: {os.fsdecode(proc.stderr).strip()}")
        return [Path(os.fsdecode(n)) for n in proc.stdout.split(b"\0") if n]

    @cached_property
    def workflows(self):
        files = []
        for host in (".gitea", ".github"):
            folder = self.path / host / "workflows"
            if folder.is_dir():
                files.extend(p for p in sorted(folder.iterdir())
                             if p.suffix in (".yml", ".yaml") and p.is_file())
        return files

    @cached_property
    def config(self):
        if "pyproject.toml" not in self.files:
            return {}
        try:
            return tomllib.loads(read(self.files["pyproject.toml"]))
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"pyproject.toml: {exc}") from exc


def read(path):
    if path.is_symlink():
        raise OSError(f"{path}: refusing to follow symlink")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def licence(repo):
    for name in repo.files:
        if name.upper().startswith(("LICENSE", "LICENCE", "COPYING")):
            return passed(name)
    for path in repo.readmes:
        if "Private. All rights reserved." in read(path):
            return passed(f"{path.name} private notice")
    return failed("no LICENSE*, LICENCE*, COPYING* or private notice in README")


def readme(repo):
    counts = []
    for path in repo.readmes:
        count = sum(bool(line.strip()) for line in read(path).splitlines())
        if count >= 10:
            return passed(f"{path.name} ({count} non-blank lines)")
        counts.append(f"{path.name} ({count} non-blank lines)")
    return failed(", ".join(counts) or "no README file")


def changelog(repo):
    for name, path in repo.files.items():
        if name.lower().startswith(("changelog", "news")) and path.stat().st_size:
            return passed(name)
    folder = repo.path / "changelog.d"
    if folder.is_dir() and any(folder.iterdir()):
        return passed("changelog.d/")
    return failed("no non-empty CHANGELOG*, NEWS* or changelog.d/")


def build(repo):
    for path in repo.justfiles:
        match = re.search(r"^@?(test|check|ci)(?:[ \t]+[^:\n]*)?:(?!=)", read(path), re.M)
        if match:
            return passed(f"{path.name} recipe {match[1]}")
    if "Makefile" in repo.files:
        match = re.search(r"^(check|test)[ \t]*:(?!=)", read(repo.files["Makefile"]), re.M)
        if match:
            return passed(f"Makefile target {match[1]}")
    for name in ("tox.ini", "tox.toml", "noxfile.py"):
        if name in repo.files:
            return passed(name)
    return failed("no test command in justfile or Makefile, no tox.ini, tox.toml or noxfile.py")


def mention(repo, paths, pattern, missing):
    for path in paths:
        match = re.search(pattern, read(path), re.I)
        if match:
            return passed(f"{path.relative_to(repo.path)}: {match[0]}")
    return failed(missing)


PRE_COMMIT = ".pre-commit-config.yaml"


def lint(repo):
    for name in ("ruff", "flake8", "pylint", "black"):
        if name in repo.config.get("tool", {}):
            return passed(f"pyproject.toml tool.{name}")
    if PRE_COMMIT in repo.files:
        return passed(PRE_COMMIT)
    return mention(repo, repo.justfiles + repo.workflows, r"\b(shellcheck|ruff|eslint)\b",
                   "no linter in pyproject.toml, .pre-commit-config.yaml, justfile or workflows")


def ci(repo):
    if not repo.workflows:
        return failed("no .gitea/workflows or .github/workflows YAML file")
    names = ", ".join(str(p.relative_to(repo.path)) for p in repo.workflows)
    return mention(repo, repo.workflows,
                   r"\b(pytest|just[ \t]+(test|ci|check)|make[ \t]+(check|test)|tox|npm[ \t]+test|cargo[ \t]+test)\b",
                   f"{names}: no test step")


def holds_private_key(repo, path):
    """A .pem or .key is a secret only when it holds a private key; CA certificates are public."""
    try:
        return b"PRIVATE KEY" in (repo.path / path).read_bytes()
    except OSError:
        return True  # unreadable: report it rather than assume it's safe


def secrets(repo):
    hits = [str(p) for p in repo.tracked if p.name in (".env", "id_rsa", "id_ed25519")
            or (p.name.endswith((".pem", ".key")) and holds_private_key(repo, p))]
    if hits:
        return failed("tracked: " + ", ".join(hits[:5]))
    hooks = [repo.files[PRE_COMMIT]] if PRE_COMMIT in repo.files else []
    return mention(repo, hooks + repo.justfiles + repo.workflows,
                   r"\b(gitleaks|trufflehog|detect-secrets|detect-private-key|jscrub)\b",
                   "no secret scanner configured")


def version(repo):
    project = repo.config.get("project", {})
    if not isinstance(project.get("scripts"), dict):
        return result("n/a", "no [project.scripts] in pyproject.toml")
    roots = {"src", project.get("name", "").replace("-", "_")}
    roots.update(v.split(".")[0].split(":")[0] for v in project["scripts"].values()
                 if isinstance(v, str))
    roots.update(p.parts[0] for p in repo.tracked if len(p.parts) == 2 and p.name == "__init__.py")
    for path in repo.tracked:
        if len(path.parts) > 1 and path.parts[0] in roots and path.suffix == ".py":
            if "--version" in read(repo.path / path):
                return passed(f"{path}: --version")
    return failed("no --version in tracked src/ or package *.py files")


CHECKS = {"S1": licence, "S4": readme, "S5": changelog, "S7": build,
          "T8": lint, "B2": ci, "B4": secrets, "S2": version}


def inspect_repo(path):
    checks = {}
    try:
        repo = Repo(path)
    except OSError as exc:
        checks = {code: failed(exc) for code in CHECKS}
    else:
        for code, check in CHECKS.items():
            try:
                checks[code] = check(repo)
            except (OSError, ValueError) as exc:
                checks[code] = failed(exc)
    return {"repo": path.name, "path": str(path), "checks": checks}


def table(rows):
    width = max([4] + [len(row["repo"]) for row in rows])
    labels = {"pass": "PASS", "fail": "fail", "n/a": "-"}
    print(f"{'repo':<{width}}", *(f"{code:>4}" for code in CHECKS), "passes")
    for row in rows:
        cells = [labels[c["result"]] for c in row["checks"].values()]
        print(f"{row['repo']:<{width}}", *(f"{s:>4}" for s in cells), f"{cells.count('PASS'):>6}")
    for row in rows:
        for code, check in row["checks"].items():
            if check["result"] == "fail":
                print(f"  {row['repo']} {code}: {check['reason']}")


def is_repo(path):
    if not (path / ".git").exists():
        return False
    probe = subprocess.run(["git", "rev-parse", "--show-prefix"], cwd=path, capture_output=True)
    return probe.returncode == 0 and probe.stdout == b"\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", metavar="PATH", nargs="*")
    parser.add_argument("--root", type=Path, default=Path("/opt/proj"), metavar="DIR")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--version", action="version", version="repo_hygiene 1.0")
    args = parser.parse_intermixed_args()
    paths = []
    try:
        for name in args.paths:
            path = Path(name).absolute()
            if not is_repo(path):
                print(f"repo_hygiene: {name}: not a git repository", file=sys.stderr)
                return 2
            paths.append(path)
        if not paths:
            paths = [p for p in sorted(args.root.absolute().iterdir())
                     if (p / ".git").is_dir() and is_repo(p)]
    except OSError as exc:
        parser.error(str(exc))
    rows = [inspect_repo(path) for path in paths]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        table(rows)
    return int(args.strict and any(c["result"] == "fail" for row in rows
                                   for c in row["checks"].values()))


if __name__ == "__main__":
    sys.exit(main())
