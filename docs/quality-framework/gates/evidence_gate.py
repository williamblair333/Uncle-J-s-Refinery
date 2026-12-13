"""Compare rebuilt CAD figure evidence with a tracked manifest.

checks.json is {"moved": bool, "views": [{fig, crossings, exploded: bool, labels: [numerals]}]}, no other keys.
Labels must be in the numerals map; moving parts need an exploded view carrying every numeral.
With --tracked-numerals the file must equal the canonical bytes of the rebuilt map; the rebuild decides.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib


PASS = "PASS"
FAIL = "FAIL"
SCHEMA = "qf-evidence/2"
TOOL = "pdftoppm"
DPI = 100
NUMBER = re.compile(r"[0-9]+")
CANONICAL_NUMERAL = re.compile(r"0|[1-9][0-9]*")
HASH = re.compile(r"[0-9a-fA-F]{64}")
STEP_COMMENT = rb"(?>/\*.*?\*/)"
STEP_STRING = rb"(?>'(?:[^']|'')*')"
STEP_TRIVIA = rb"(?:\s|" + STEP_COMMENT + rb")*"
STEP_IGNORED = re.compile(STEP_COMMENT + rb"|" + STEP_STRING, re.S)
STEP_BOUNDARY = re.compile(STEP_IGNORED.pattern + rb"|;", re.S)
STEP_SECTION = re.compile(STEP_TRIVIA + rb"(HEADER|ENDSEC|DATA)" + STEP_TRIVIA, re.S)
STEP_TIME = re.compile(
    STEP_TRIVIA + rb"FILE_NAME" + STEP_TRIVIA + rb"\(" + STEP_TRIVIA
    + STEP_STRING + STEP_TRIVIA + rb"," + STEP_TRIVIA + rb"(" + STEP_STRING + rb")",
    re.S,
)
STEP_SOLID = re.compile(rb"^\s*#\d+\s*=\s*MANIFOLD_SOLID_BREP\s*\(")
PGM_HEADER = re.compile(rb"P5\s+(\d+)\s+(\d+)\s+255\n")
RENDER_VERSION = re.compile(rb"pdftoppm version [0-9][0-9.]*")


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise EvidenceError("invalid arguments")


class EvidenceFailure(Exception):
    """The build or manifest failed a gate check."""


class EvidenceError(Exception):
    """The input could not be evaluated."""


def digest(data):
    return sha256(data).hexdigest()


def step_hash(data):
    in_header = False
    start = 0
    for boundary in STEP_BOUNDARY.finditer(data):
        if boundary[0] != b";":
            continue
        end = boundary.start()
        section = STEP_SECTION.fullmatch(data, start, end)
        if section:
            if section[1] != b"HEADER":
                break
            in_header = True
        elif in_header:
            timestamp = STEP_TIME.match(data, start, end)
            if timestamp:
                first, last = timestamp.span(1)
                return digest(data[:first] + b"'T'" + data[last:])
        start = boundary.end()
    return digest(data)


def count_solids(step_data):
    total = 0
    section_count = None
    for statement in STEP_IGNORED.sub(b" ", step_data).split(b";"):
        keyword = statement.strip()
        if keyword == b"DATA":
            section_count = 0
        elif keyword == b"ENDSEC" and section_count is not None:
            total += section_count
            section_count = None
        elif section_count is not None and STEP_SOLID.match(statement):
            section_count += 1
    return total


def run_renderer(*args, check_stderr=False):
    try:
        result = subprocess.run([TOOL, *args], capture_output=True)
    except FileNotFoundError:
        raise EvidenceError("pdftoppm missing") from None
    if check_stderr and result.stderr:
        raise EvidenceError("pdftoppm reported errors")
    if result.returncode:
        raise EvidenceError("pdftoppm failed")
    return result


def render_version():
    result = run_renderer("-v")
    lines = (result.stderr or result.stdout).splitlines()
    if not lines or not RENDER_VERSION.fullmatch(lines[0]):
        raise EvidenceError("pdftoppm version unrecognised")
    return lines[0].decode("ascii")


def page_hashes(pdf):
    # With no output prefix, pdftoppm streams one PGM image per page to stdout.
    result = run_renderer("-r", str(DPI), "-gray", str(pdf.resolve()), check_stderr=True)
    data = result.stdout
    hashes = []
    position = 0
    while position < len(data):
        header = PGM_HEADER.match(data, position)
        if not header:
            raise EvidenceError("invalid pdftoppm output")
        width, height = map(int, header.groups())
        end = header.end() + width * height
        if not width or not height or end > len(data):
            raise EvidenceError("invalid pdftoppm output")
        hashes.append(digest(data[position:end]))
        position = end
    if not hashes:
        raise EvidenceError("zero pages rendered")
    return hashes


def is_numeral(value):
    return isinstance(value, str) and NUMBER.fullmatch(value) is not None


def numeral_order(value):
    digits = value.lstrip("0")
    return len(digits), digits, value


def is_count(value):
    return type(value) is int and value >= 0


def is_hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def list_of(value, predicate):
    return isinstance(value, list) and all(map(predicate, value))


def is_strict_numerals(value):
    return (
        list_of(value, is_numeral)
        and all(int(a) < int(b) for a, b in zip(value, value[1:]))
    )


def validate_manifest(manifest):
    if manifest.get("schema") != SCHEMA:
        raise EvidenceFailure("schema: invalid schema")
    tables = {
        "render": {"tool": str, "version": str, "dpi": int},
        "hashes": {"step": is_hash, "stl_bodies": lambda v: list_of(v, is_hash),
                   "numerals": is_hash,
                   "svg": lambda v: list_of(v, is_hash),
                   "pdf_pages": lambda v: list_of(v, is_hash)},
        "counts": {"solids": is_count, "bodies": is_count,
                   "numerals": is_strict_numerals,
                   "crossings": lambda v: list_of(v, is_count), "pages": is_count},
    }
    for table, fields in tables.items():
        values = manifest.get(table)
        if not isinstance(values, dict):
            raise EvidenceFailure(f"schema: invalid {table}")
        for key, predicate in fields.items():
            value = values.get(key)
            valid = type(value) is predicate if isinstance(predicate, type) else predicate(value)
            if not valid:
                raise EvidenceFailure(f"schema: invalid {table}.{key}")


def unique_object(pairs):
    mapping = {}
    for key, value in pairs:
        if key in mapping:
            raise ValueError("duplicate JSON key")
        mapping[key] = value
    return mapping


def load_json(path, label):
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise EvidenceError(f"invalid {label} JSON") from None


def valid_view(view):
    if not isinstance(view, dict) or set(view) != {"fig", "crossings", "exploded", "labels"}:
        return False
    labels = view["labels"]
    return (
        is_count(view["fig"]) and is_count(view["crossings"])
        and type(view["exploded"]) is bool
        and list_of(labels, lambda v: isinstance(v, str) and CANONICAL_NUMERAL.fullmatch(v) is not None)
        and len(set(labels)) == len(labels)
    )


def checks_views(path):
    checks = load_json(path, "checks")
    if not isinstance(checks, dict) or set(checks) != {"moved", "views"}:
        raise EvidenceError("invalid checks JSON")
    moved, views = checks["moved"], checks["views"]
    if type(moved) is not bool or not isinstance(views, list) or not all(map(valid_view, views)):
        raise EvidenceError("invalid checks JSON")
    views = sorted(views, key=lambda view: view["fig"])
    if any(view["fig"] != fig for fig, view in enumerate(views, start=1)):
        raise EvidenceError("invalid checks JSON")
    return moved, views


def no_symlink_on_path(path):
    """True when no component of the path (folders included) is a symlink."""
    absolute = Path(os.path.abspath(path))
    return os.path.realpath(absolute) == str(absolute)


def write_numerals_out(path, build_dir, data):
    """Write the canonical numerals file atomically, never into the build and never through a symlink."""
    if not no_symlink_on_path(path.parent) or os.path.islink(path):
        raise EvidenceError("numerals output path has a symlink")
    if os.path.lexists(path) and not path.is_file():
        raise EvidenceError("numerals output is not a regular file")
    build_real = os.path.realpath(build_dir)
    out_real = os.path.realpath(path)
    if out_real == build_real or out_real.startswith(build_real + os.sep):
        raise EvidenceError("numerals output is inside the build dir")
    temp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        with open(temp, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)


def canonical_numerals(mapping):
    return json.dumps(mapping, sort_keys=True, separators=(",", ":")).encode("utf-8")


def check_exploded(mapping, moved, views):
    for view in views:
        bad = [label for label in view["labels"] if label not in mapping]
        if bad:
            raise EvidenceFailure(
                f"labels: FIG {view['fig']} labels numeral {min(bad, key=numeral_order)}"
                " not in the numerals map"
            )
    exploded = [view for view in views if view["exploded"]]
    if moved and not exploded:
        raise EvidenceFailure("exploded: parts move but no exploded view")
    for view in exploded:
        lacking = set(mapping) - set(view["labels"])
        if lacking:
            raise EvidenceFailure(
                f"exploded: FIG {view['fig']} lacks numerals "
                + ", ".join(sorted(lacking, key=numeral_order))
            )
    if not moved and exploded:
        raise EvidenceFailure(f"exploded: FIG {exploded[0]['fig']} is exploded but no parts move")


def numeral_failure(missing=(), extra=()):
    details = []
    for label, numbers in (("missing", missing), ("extra", extra)):
        if numbers:
            details.append(f"{label} {', '.join(sorted(numbers, key=numeral_order))}")
    if details:
        raise EvidenceFailure(f"numerals: {', '.join(details)}")


def reject_symlink(path, label):
    if path.is_symlink():
        raise EvidenceError(f"symlinked {label}")


def collect(args, version, manifest=None):
    stem = args.stem
    if not stem or Path(stem).name != stem or stem in {".", ".."}:
        raise EvidenceError("invalid stem")
    build = args.build_dir
    patent = build / "patent"
    step, stl = build / f"{stem}.step", build / f"{stem}.stl"
    bodies_dir = build / f"{stem}-bodies"
    pdf = patent / f"{stem}.pdf"
    numerals_path = patent / f"{stem}-numerals.json"
    checks_path = patent / f"{stem}-checks.json"
    for label, path in zip(("STEP", "PDF", "numerals JSON", "checks JSON"),
                           (step, pdf, numerals_path, checks_path)):
        reject_symlink(path, label)
        if not path.is_file():
            raise EvidenceError(f"missing {label}")
    if os.path.lexists(stl):
        raise EvidenceFailure("stl: combined STL present")
    if not bodies_dir.is_dir():
        raise EvidenceError("missing STL bodies dir")

    body_pattern = re.compile(r"[0-9]+\.stl")
    body_files = sorted(bodies_dir.iterdir())
    if not body_files:
        raise EvidenceError("missing STL bodies")
    for path in body_files:
        if body_pattern.fullmatch(path.name):
            reject_symlink(path, "STL body")
            if path.is_file():
                continue
        raise EvidenceFailure(f"stl: unexpected body file {path.name}")
    width = max(2, len(str(len(body_files))))
    if any(path.name != f"{index:0{width}d}.stl"
           for index, path in enumerate(body_files, start=1)):
        raise EvidenceFailure("stl: body files not 1..N")

    sheet_pattern = re.compile(re.escape(stem) + r"-sheet[0-9]+\.svg")
    sheets = []
    for path in patent.iterdir():
        if sheet_pattern.fullmatch(path.name):
            reject_symlink(path, "SVG sheet")
            if path.is_file():
                sheets.append(path)
    if not sheets:
        raise EvidenceError("missing SVG sheets")
    sheets.sort(key=lambda path: (len(path.name), path.name))
    if any(path.name != f"{stem}-sheet{index}.svg"
           for index, path in enumerate(sheets, start=1)):
        raise EvidenceFailure("svg: sheets not 1..N")

    moved, views = checks_views(checks_path)
    crossings = [view["crossings"] for view in views]
    if not crossings:
        raise EvidenceFailure("crossings: no views")
    if any(crossings):
        raise EvidenceFailure(f"crossings: {sum(crossings)} crossings")

    mapping = load_json(numerals_path, "numerals")
    if not isinstance(mapping, dict) or any(
        not CANONICAL_NUMERAL.fullmatch(key) or not isinstance(value, str)
        for key, value in mapping.items()
    ):
        raise EvidenceError("invalid numerals JSON")
    numerals = set(mapping)
    if not numerals:
        raise EvidenceFailure("numerals: no numerals")
    if manifest is not None:
        expected = set(manifest["counts"]["numerals"])
        numeral_failure(expected - numerals, numerals - expected)
    check_exploded(mapping, moved, views)

    step_data = step.read_bytes()
    solids = count_solids(step_data)
    if not solids:
        raise EvidenceFailure("counts.solids: no solids")
    if solids != len(body_files):
        raise EvidenceFailure(
            f"counts.solids: {solids} solids but {len(body_files)} body files"
        )

    svg_data = [sheet.read_bytes() for sheet in sheets]
    body_data = [body.read_bytes() for body in body_files]
    pages = page_hashes(pdf)
    return mapping, {
        "schema": SCHEMA,
        "render": {"tool": TOOL, "version": version, "dpi": DPI},
        "hashes": {"step": step_hash(step_data),
                   "stl_bodies": [digest(data) for data in body_data],
                   "numerals": digest(canonical_numerals(mapping)),
                   "svg": [digest(data) for data in svg_data], "pdf_pages": pages},
        "counts": {"solids": solids,
                   "bodies": len(body_files),
                   "numerals": sorted(numerals, key=numeral_order),
                   "crossings": crossings, "pages": len(pages)},
    }


def compare(manifest, actual):
    for key in ("solids", "bodies", "crossings", "pages"):
        expected, found = manifest["counts"][key], actual["counts"][key]
        if expected != found:
            raise EvidenceFailure(f"counts.{key}: expected {expected}, got {found}")
    for key in ("step", "stl_bodies", "numerals", "svg", "pdf_pages"):
        expected, found = manifest["hashes"][key], actual["hashes"][key]
        scalar = isinstance(expected, str)
        if scalar:
            expected, found = [expected], [found]
        if len(expected) != len(found):
            raise EvidenceFailure(f"hashes.{key}: expected {len(expected)}, got {len(found)}")
        for index, (wanted, got) in enumerate(zip(expected, found), start=1):
            if wanted != got:
                field = key if scalar else f"{key}[{index}]"
                raise EvidenceFailure(f"hashes.{field}: expected {wanted[:12]}, got {got[:12]}")


def manifest_text(manifest):
    lines = []
    for key, value in manifest.items():
        if isinstance(value, dict):
            lines.extend(("", f"[{key}]"))
            lines.extend(f"{field} = {json.dumps(item, ensure_ascii=False)}"
                         for field, item in value.items())
        else:
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    return "\n".join(lines)


def main(argv=None):
    parser = ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--manifest", required=True, type=Path)
    check.add_argument("--tracked-numerals", type=Path)
    write = commands.add_parser("write")
    write.add_argument("--numerals-out", type=Path)
    for command in (check, write):
        command.add_argument("--build-dir", required=True, type=Path)
        command.add_argument("--stem", required=True)

    try:
        args = parser.parse_args(argv)
        manifest = None
        if args.command == "check":
            with args.manifest.open("rb") as source:
                manifest = tomllib.load(source)
            validate_manifest(manifest)
            if manifest["render"]["tool"] != TOOL:
                raise EvidenceFailure("render.tool: expected pdftoppm")
        version = render_version()
        if manifest is not None:
            if manifest["render"]["version"] != version:
                raise EvidenceFailure("render.version: renderer version differs")
            if manifest["render"]["dpi"] != DPI:
                raise EvidenceFailure(f"render.dpi: expected {DPI}")
        mapping, actual = collect(args, version, manifest)
        if manifest is None:
            if args.numerals_out is not None:
                write_numerals_out(args.numerals_out, args.build_dir, canonical_numerals(mapping))
            print(manifest_text(actual))
        else:
            tracked = args.tracked_numerals
            if tracked is not None:
                reject_symlink(tracked, "tracked numerals")
                if not no_symlink_on_path(tracked):
                    raise EvidenceError("tracked numerals path has a symlink")
                if not tracked.is_file():
                    raise EvidenceError("missing tracked numerals")
                if tracked.read_bytes() != canonical_numerals(mapping):
                    raise EvidenceFailure("numerals: tracked numerals.json differs from the build")
            compare(manifest, actual)
            print(f"{PASS} evidence: {actual['counts']['pages']} pages")
        return 0
    except EvidenceFailure as exc:
        print(f"{FAIL} evidence: {exc}")
    except EvidenceError as exc:
        print(f"ERROR evidence: {exc}")
    except Exception as exc:  # noqa: BLE001 - anything unexpected is ERROR, never PASS or a traceback
        print(f"ERROR evidence: {type(exc).__name__}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
