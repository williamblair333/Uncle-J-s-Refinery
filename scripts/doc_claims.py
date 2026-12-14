"""Check Markdown claims about repository paths and just recipes."""

import argparse
from collections.abc import Iterator
from dataclasses import asdict, dataclass
import json
import posixpath
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PATH_EXTENSIONS = {
    ".py", ".sh", ".md", ".json", ".toml", ".yml", ".yaml", ".txt", ".jsonc",
}
PLACEHOLDER = re.compile(r'[<>{}*?]|\$[A-Za-z_]|\.{3}|…')
PATH_TEXT = re.compile(r"[\w./@+~-]+")
BACKTICK_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)")
FENCE = re.compile(r"^ {0,3}(`{3,}(?!`)|~{3,})(.*)$")
RECIPE_NAME = r"[A-Za-z_][\w-]*"
JUST_CALL = re.compile(r"(?:^|[;&|])[ \t]*(?:\$[ \t]+)?just[ \t]+([^\s;&|`]+)")
RECIPE_HEADER = re.compile(rf"^@?({RECIPE_NAME})(?:[ \t]+[^:]*)?[ \t]*:(?!=)")


@dataclass(frozen=True, order=True)
class Claim:
    doc: str
    line: int
    kind: str
    claim: str

    def __str__(self) -> str:
        return f"{self.doc}:{self.line} {self.kind} {self.claim}"

    @property
    def baseline_key(self) -> tuple[str, str, str]:
        return self.doc, self.kind, self.claim


MIME = re.compile(r"(?:application|audio|font|image|text|video|multipart)/[\w.+-]+")


def is_repo_path(value: str) -> bool:
    return (
        not PLACEHOLDER.search(value)
        and not MIME.fullmatch(value)
        and not value.startswith(("/", "~", "-"))
        and bool(PATH_TEXT.fullmatch(value))
        and ("/" in value or Path(value).suffix.lower() in PATH_EXTENSIONS)
    )


def extract_claims(doc: str, content: str) -> Iterator[Claim]:
    """Yield path claims from single backticks and recipe claims from code."""
    fence = None
    for number, line in enumerate(content.splitlines(), 1):
        marker, info = match.groups() if (match := FENCE.match(line)) else ("", "")
        if fence:
            if marker.startswith(fence) and not info.strip():
                fence = None
                continue
            snippets = [line]
        elif marker and (marker.startswith("~") or "`" not in info):
            fence = marker
            continue
        else:
            snippets = [line] if line.startswith(("    ", "\t")) else []
            for span in BACKTICK_SPAN.finditer(line):
                if span[1] != "`":
                    continue
                value = span[2].strip()
                snippets.append(value)
                if is_repo_path(value):
                    normalized = posixpath.normpath(value)
                    relative = posixpath.normpath(posixpath.join(posixpath.dirname(doc), value))
                    if all(path.split("/", 1)[0] != "review" for path in (normalized, relative)):
                        yield Claim(doc, number, "path", value)

        for snippet in snippets:
            for call in JUST_CALL.finditer(snippet):
                recipe = call[1]
                if re.fullmatch(RECIPE_NAME, recipe):
                    yield Claim(doc, number, "recipe", recipe)


def recipe_names(root: Path) -> set[str]:
    try:
        summary = subprocess.run(
            ["just", "--summary"], cwd=root, check=True, capture_output=True, text=True,
        )
    except FileNotFoundError:
        justfile = root / "justfile"
        if not justfile.is_file():
            return set()
        return {
            match[1]
            for line in justfile.read_text(encoding="utf-8").splitlines()
            if (match := RECIPE_HEADER.match(line))
        }
    return set(summary.stdout.split())


def tracked_files(root: Path) -> tuple[set[str], set[str]]:
    """Tracked paths and their basenames. Empty when root isn't a git checkout."""
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files"], check=True, capture_output=True,
                             text=True).stdout.split("\n")
    except (FileNotFoundError, subprocess.CalledProcessError):
        return set(), set()
    paths = {p for p in out if p}
    return paths, {posixpath.basename(p) for p in paths}


def ignored_paths(root: Path, claims: list[str]) -> set[str]:
    """Claims git would ignore: runtime or machine-local files (state/, *.env, settings.local.json) that a doc may
    name although no checkout holds them."""
    # git check-ignore stops at the first path outside the repo, so those never go in the batch.
    claims = [c for c in claims if not posixpath.normpath(c).startswith("..")]
    if not claims:
        return set()
    def run(batch):
        return subprocess.run(["git", "-C", str(root), "check-ignore", "--no-index", "--stdin"],
                              input="\n".join(batch), capture_output=True, text=True)

    try:
        r = run(claims)
        if r.returncode in (0, 1):
            lines = r.stdout.splitlines()
        else:
            # One bad claim aborts the whole batch (e.g. "beyond a symbolic link" for a path through a symlinked
            # .venv), which would drop every ignore. Ask per claim; a claim that still errors stays a miss.
            lines = [line for c in claims if (rc := run([c])).returncode == 0 for line in rc.stdout.splitlines()]
    except FileNotFoundError:
        return set()
    return {line.rstrip("/") for line in lines} | set(lines)


def path_exists(root: Path, doc: Path, claim: str, tracked: set[str], names: set[str]) -> bool:
    if (root / claim).exists() or (doc.parent / claim).exists():
        return True
    if "/" not in claim:  # a bare name ("mw_search.py") names a file, not a location: any tracked file of that name
        return claim in names
    return any(p.endswith("/" + claim) for p in tracked)  # a partial path ("memweave/mw_search.py")


def check(root: Path) -> tuple[int, list[Claim]]:
    docs = [root / name for name in ("README.md", "CLAUDE.md", "AGENTS.md")]
    # Top-level docs only: docs/superpowers/ and docs/proposals/ hold dated plans and specs that describe files as
    # they were planned, which aren't claims about the repo today.
    docs.extend(sorted((root / "docs").glob("*.md")))
    recipes = recipe_names(root)
    tracked, names = tracked_files(root)
    total = 0
    misses = []
    for doc in docs:
        if not doc.is_file():
            continue
        for claim in extract_claims(doc.relative_to(root).as_posix(), doc.read_text(encoding="utf-8")):
            total += 1
            if claim.kind == "recipe":
                exists = claim.claim in recipes
            else:
                exists = path_exists(root, doc, claim.claim, tracked, names)
            if not exists:
                misses.append(claim)
    ignored = ignored_paths(root, [m.claim for m in misses if m.kind == "path"])
    misses = [m for m in misses if not (m.kind == "path" and (m.claim in ignored or m.claim.rstrip("/") in ignored))]
    return total, sorted(misses)


def read_baseline(path: Path) -> set[tuple[str, str, str]]:
    entries = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("|", 3)
        if len(fields) != 4 or not all(field.strip() for field in fields):
            raise ValueError(f"{path}:{number}: expected doc|kind|claim|reason")
        doc, kind, claim, _ = fields
        entries.add((doc, kind, claim))
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="output misses as JSON")
    parser.add_argument("--baseline", type=Path, help="subtract known misses")
    parser.add_argument("--write-baseline", type=Path, help="write misses with TODO reasons")
    args = parser.parse_args()

    try:
        _, misses = check(ROOT)
        if args.baseline:
            baseline = read_baseline(args.baseline)
            misses = [miss for miss in misses if miss.baseline_key not in baseline]
        if args.write_baseline:
            keys = sorted({miss.baseline_key for miss in misses})
            args.write_baseline.write_text(
                "".join("|".join((*key, "TODO")) + "\n" for key in keys), encoding="utf-8",
            )
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"{exc}\n")

    if args.json:
        print(json.dumps([asdict(miss) for miss in misses], indent=2))
    else:
        for miss in misses:
            print(miss)
    return int(bool(misses))


if __name__ == "__main__":
    raise SystemExit(main())
