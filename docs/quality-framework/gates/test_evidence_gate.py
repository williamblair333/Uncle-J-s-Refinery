"""Exercise the evidence gate against synthetic CAD build artifacts."""

from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tomllib

import pytest

from .evidence_gate import count_solids, step_hash


GATE = Path(__file__).with_name("evidence_gate.py")
STEM = "figure"
VERTICES = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
            (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
FACES = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1),
         (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0)]
STEP = (
    b"ISO-10303-21;\n"
    b"HEADER;\n"
    b"FILE_NAME('a''b, c','2026-01-01T00:00:00',('author'));\n"
    b"ENDSEC;\n"
    b"DATA;\n"
    b"#1=MANIFOLD_SOLID_BREP('body1',#10);\n"
    b"#2=MANIFOLD_SOLID_BREP('body2',#20);\n"
    b"ENDSEC;\n"
    b"END-ISO-10303-21;\n"
)


def cube_stl(faces=FACES, binary=False):
    if binary:
        header = b"solid cube".ljust(80, b"\0")
        facets = [
            struct.pack("<12fH", 0, 0, 0, *(axis for i in face for axis in VERTICES[i]), 0)
            for face in faces
        ]
        return header + struct.pack("<I", len(faces)) + b"".join(facets)
    lines = ["solid cube"]
    for face in faces:
        lines.extend(("facet normal 0 0 0", "outer loop"))
        lines.extend("vertex {} {} {}".format(*VERTICES[i]) for i in face)
        lines.extend(("endloop", "endfacet"))
    return ("\n".join([*lines, "endsolid cube"]) + "\n").encode()


def minimal_pdf(page_count=1):
    page_ids = " ".join(f"{4 + index} 0 R" for index in range(page_count))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{page_ids}] /Count {page_count} >>".encode(),
        b"<< /Length 0 >>\nstream\nendstream",
        *[b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Contents 3 0 R >>"]
        * page_count,
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(data))
        data.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        data.extend(f"{offset:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Root 1 0 R /Size {len(objects) + 1} >>\n"
                f"startxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


def invoke(command, build, *args, env=None):
    return subprocess.run(
        [sys.executable, "-B", str(GATE), command, "--build-dir", str(build),
         "--stem", STEM, *map(str, args)],
        capture_output=True, text=True, env=env,
    )


@pytest.fixture
def build(tmp_path):
    patent = tmp_path / "patent"
    patent.mkdir()
    bodies = tmp_path / f"{STEM}-bodies"
    bodies.mkdir()
    (bodies / "01.stl").write_bytes(cube_stl())
    (bodies / "02.stl").write_bytes(cube_stl(binary=True))
    (tmp_path / f"{STEM}.step").write_bytes(STEP)
    (patent / f"{STEM}-sheet1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        encoding="utf-8",
    )
    (patent / f"{STEM}.pdf").write_bytes(minimal_pdf())
    (patent / f"{STEM}-numerals.json").write_text(
        '{"12":"private-part-b","10":"private-part-a"}', encoding="utf-8",
    )
    write_checks(tmp_path)
    return tmp_path


def view(fig=1, crossings=0, exploded=False, labels=("10", "12")):
    return {"fig": fig, "crossings": crossings, "exploded": exploded, "labels": list(labels)}


def write_checks(build, moved=False, views=None):
    checks = {"moved": moved, "views": [view()] if views is None else views}
    (build / "patent" / f"{STEM}-checks.json").write_text(json.dumps(checks), encoding="utf-8")


def write_manifest(build):
    result = invoke("write", build)
    assert result.returncode == 0, (result.stdout, result.stderr)
    path = build / "evidence.toml"
    path.write_text(result.stdout, encoding="utf-8")
    return path


def replace_manifest(path, old, new):
    original = path.read_text(encoding="utf-8")
    assert old in original
    path.write_text(original.replace(old, new), encoding="utf-8")


def check(build, manifest, prefix, *args, env=None):
    result = invoke("check", build, "--manifest", manifest, *args, env=env)
    assert result.returncode == (0 if prefix.startswith("PASS") else 1)
    assert not result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(prefix)
    return lines[0]


def test_round_trip(build):
    manifest = write_manifest(build)
    evidence = tomllib.loads(manifest.read_text(encoding="utf-8"))
    assert evidence["schema"] == "qf-evidence/2"
    assert evidence["counts"] == {"solids": 2, "bodies": 2,
                                  "numerals": ["10", "12"], "crossings": [0], "pages": 1}
    assert len(evidence["hashes"]["stl_bodies"]) == 2
    check(build, manifest, "PASS evidence:")


def test_step_time():
    updated = STEP.replace(b"2026-01-01T00:00:00", b"2026-12-11T00:00:00")
    assert step_hash(STEP) == step_hash(updated)
    assert step_hash(STEP) != step_hash(STEP.replace(b"author", b"other"))


def test_crossings_policy(build):
    manifest = write_manifest(build)
    replace_manifest(manifest, "crossings = [0]", "crossings = [1]")
    write_checks(build, views=[view(crossings=1)])
    check(build, manifest, "FAIL evidence: crossings:")


def test_missing_numeral(build):
    manifest = write_manifest(build)
    (build / "patent" / f"{STEM}-numerals.json").write_text(
        '{"10":"private-part-a"}', encoding="utf-8",
    )
    assert check(build, manifest, "FAIL evidence: numerals:") == (
        "FAIL evidence: numerals: missing 12"
    )


def test_renderer_missing(build):
    manifest = write_manifest(build)
    empty = build / "empty"
    empty.mkdir()
    check(build, manifest, "ERROR evidence: pdftoppm missing", env={**os.environ, "PATH": str(empty)})


def test_renderer_version_mismatch(build):
    manifest = write_manifest(build)
    replace_manifest(manifest, "version = \"pdftoppm", "version = \"different pdftoppm")
    check(build, manifest, "FAIL evidence: render.version:")


def test_multiple_pdf_pages(build):
    (build / "patent" / f"{STEM}.pdf").write_bytes(minimal_pdf(2))
    manifest = write_manifest(build)
    evidence = tomllib.loads(manifest.read_text(encoding="utf-8"))
    assert evidence["counts"]["pages"] == len(evidence["hashes"]["pdf_pages"]) == 2
    check(build, manifest, "PASS evidence:")


def assert_write_failure(build, message, **kwargs):
    result = invoke("write", build, **kwargs)
    assert result.returncode == 1
    assert result.stdout == message + "\n"
    assert not result.stderr


def test_canonical_numerals_hash(build):
    manifest = write_manifest(build)
    canonical = b'{"10":"private-part-a","12":"private-part-b"}'
    digest = sha256(canonical).hexdigest()
    assert tomllib.loads(manifest.read_text(encoding="utf-8"))["hashes"]["numerals"] == digest
    mapping = build / "patent" / f"{STEM}-numerals.json"
    mapping.write_bytes(canonical + b"\n")
    check(build, manifest, "PASS evidence:")
    mapping.write_bytes(canonical.replace(b"part-a", b"part-c"))
    check(build, manifest, "FAIL evidence: hashes.numerals:")
    replace_manifest(manifest, f'numerals = "{digest}"\n', "")
    check(build, manifest, "FAIL evidence: schema: invalid hashes.numerals")


@pytest.mark.parametrize(("label", "invalid"), [
    ("numerals", '{"10":"discarded","10":"private-part-a","12":"private-part-b"}'),
    ("checks", '{"moved":false,"views":[{"fig":1,"crossings":1,"crossings":0,'
               '"exploded":false,"labels":[]}]}'),
])
def test_duplicate_json_keys(build, label, invalid):
    (build / "patent" / f"{STEM}-{label}.json").write_text(invalid, encoding="utf-8")
    assert_write_failure(build, f"ERROR evidence: invalid {label} JSON")


@pytest.mark.parametrize(("first", "second"), [(1, 1), (1, 3)], ids=["duplicate", "gap"])
def test_fig_ids_must_be_unique_and_contiguous(build, first, second):
    write_checks(build, views=[view(first), view(second)])
    assert_write_failure(build, "ERROR evidence: invalid checks JSON")


@pytest.mark.parametrize(("label", "empty", "message"), [
    ("checks", '{"moved":false,"views":[]}', "crossings: no views"),
    ("numerals", '{}', "numerals: no numerals"),
])
def test_empty_evidence_policy(build, label, empty, message):
    (build / "patent" / f"{STEM}-{label}.json").write_text(empty, encoding="utf-8")
    assert_write_failure(build, f"FAIL evidence: {message}")


def test_step_without_solids(build):
    (build / f"{STEM}.step").write_bytes(STEP.replace(b"MANIFOLD_SOLID_BREP", b"NO_SOLIDS"))
    assert_write_failure(build, "FAIL evidence: counts.solids: no solids")


def test_combined_stl_present(build):
    manifest = write_manifest(build)
    (build / f"{STEM}.stl").write_bytes(cube_stl())
    check(build, manifest, "FAIL evidence: stl: combined STL present")


def test_dangling_combined_stl_present(build):
    (build / f"{STEM}.stl").symlink_to(build / "missing.stl")
    assert_write_failure(build, "FAIL evidence: stl: combined STL present")


def test_missing_and_empty_bodies_dir(build):
    bodies = build / f"{STEM}-bodies"
    for path in bodies.iterdir():
        path.unlink()
    assert_write_failure(build, "ERROR evidence: missing STL bodies")
    bodies.rmdir()
    assert_write_failure(build, "ERROR evidence: missing STL bodies dir")


@pytest.mark.parametrize("name", ["notes.txt", "03.stl"])
def test_unexpected_body_entry(build, name):
    entry = build / f"{STEM}-bodies" / name
    if name.endswith(".stl"):
        entry.mkdir()
    else:
        entry.touch()
    assert_write_failure(build, f"FAIL evidence: stl: unexpected body file {name}")


@pytest.mark.parametrize("name", ["2.stl", "03.stl", "002.stl"])
def test_body_files_must_be_contiguous_and_padded(build, name):
    bodies = build / f"{STEM}-bodies"
    (bodies / "02.stl").rename(bodies / name)
    assert_write_failure(build, "FAIL evidence: stl: body files not 1..N")


@pytest.mark.parametrize(("relative", "label"), [
    (f"{STEM}.step", "STEP"),
    (f"patent/{STEM}.pdf", "PDF"),
    (f"patent/{STEM}-sheet1.svg", "SVG sheet"),
    (f"patent/{STEM}-numerals.json", "numerals JSON"),
    (f"patent/{STEM}-checks.json", "checks JSON"),
    (f"{STEM}-bodies/01.stl", "STL body"),
])
@pytest.mark.parametrize("dangling", [False, True])
def test_symlinked_input(build, relative, label, dangling):
    path = build / relative
    target = build / "target"
    path.rename(target)
    path.symlink_to(target)
    if dangling:
        target.unlink()
    assert_write_failure(build, f"ERROR evidence: symlinked {label}")


@pytest.mark.parametrize(("section", "expected"), [
    (b"DATA; /* comment\n#9=MANIFOLD_SOLID_BREP('ignored',#9);\n*/\n", 2),
    (b"DATA;\n    ", 2),
    (b"DATA;\n#9=MANIFOLD_SOLID_BREP('first',#9);\nENDSEC;\nDATA;\n", 3),
    (b"DATA;\n/* comment\nENDSEC;\n*/\n", 2),
    (b"DATA;\n#9=OTHER('text'';\n#8=MANIFOLD_SOLID_BREP('');');\n", 2),
], ids=["commented-entity", "indentation", "multiple-sections", "commented-endsec",
        "quoted-entity"])
def test_step_solid_statements(section, expected):
    assert count_solids(STEP.replace(b"DATA;\n", section)) == expected


@pytest.mark.parametrize("separator", [b" ", b"\n"], ids=["one-line", "multi-line"])
def test_step_hash_masks_header_timestamp(separator):
    header = separator.join([
        b"HEADER;",
        b"FILE_DESCRIPTION(('text''; ENDSEC;'),'2;1');",
        b"FILE_NAME('a''b, c', /* timestamp */ '2026-01-01T00:00:00',('author'));",
        b"ENDSEC;",
    ])
    start = STEP.index(b"HEADER;")
    end = STEP.index(b"DATA;")
    step = STEP[:start] + header + b"\n" + STEP[end:]
    assert step_hash(step) == step_hash(step.replace(b"2026-01-01", b"2026-01-02"))
    assert step_hash(step) != step_hash(step.replace(b"author", b"editor"))


def test_step_hash_preserves_quoted_and_commented_file_names():
    step = STEP.replace(
        b"HEADER;\n",
        b"HEADER;\n/* comment; ENDSEC;\nFILE_NAME('fake','comment');\n*/\n",
    ).replace(
        b"DATA;\n",
        b"DATA;\n#9=OTHER('text''; HEADER;\nFILE_NAME(''fake'',''data'');');\n",
    )
    expected = step.replace(b"'2026-01-01T00:00:00'", b"'T'")
    assert step_hash(step) == sha256(expected).hexdigest()

    no_header_record = step.replace(STEP.splitlines()[2] + b"\n", b"")
    assert step_hash(no_header_record) == sha256(no_header_record).hexdigest()


def test_step_comment_mention_not_counted(build):
    comment_step = (
        b"ISO-10303-21;\n"
        b"HEADER;\n"
        b"FILE_DESCRIPTION(('MANIFOLD_SOLID_BREP'),'2;1');\n"
        b"FILE_NAME('a','2026-01-01T00:00:00',('author'));\n"
        b"ENDSEC;\n"
        b"DATA;\n"
        b"/* #1=MANIFOLD_SOLID_BREP('commented',#10); */\n"
        b"ENDSEC;\n"
        b"END-ISO-10303-21;\n"
    )
    (build / f"{STEM}.step").write_bytes(comment_step)
    assert_write_failure(build, "FAIL evidence: counts.solids: no solids")


def test_solids_bodies_mismatch(build):
    one_solid = STEP.replace(b"#2=MANIFOLD_SOLID_BREP('body2',#20);\n", b"")
    (build / f"{STEM}.step").write_bytes(one_solid)
    assert_write_failure(build, "FAIL evidence: counts.solids: 1 solids but 2 body files")


@pytest.mark.parametrize("bad_numerals", [
    '["10", "10"]',
    '["12", "10"]',
])
def test_manifest_numerals_order_and_duplicates(build, bad_numerals):
    manifest = write_manifest(build)
    replace_manifest(manifest, '["10", "12"]', bad_numerals)
    check(build, manifest, "FAIL evidence: schema: invalid counts.numerals")


@pytest.mark.parametrize("suffix", ["01", "3"])
def test_sheets_must_be_canonical_and_contiguous(build, suffix):
    patent = build / "patent"
    (patent / f"{STEM}-sheet{suffix}.svg").write_bytes(
        (patent / f"{STEM}-sheet1.svg").read_bytes()
    )
    assert_write_failure(build, "FAIL evidence: svg: sheets not 1..N")


def test_numerals_reject_leading_zeros(build):
    (build / "patent" / f"{STEM}-numerals.json").write_text(
        '{"0":"zero","01":"leading-zero"}', encoding="utf-8",
    )
    assert_write_failure(build, "ERROR evidence: invalid numerals JSON")


def test_sheet_rejects_separator(build):
    patent = build / "patent"
    (patent / f"{STEM}-sheet1.svg").rename(patent / f"{STEM}-sheet-1.svg")
    assert_write_failure(build, "ERROR evidence: missing SVG sheets")


def renderer_env(build, version, render_stderr=b"", render_status=0):
    renderer = build / "pdftoppm"
    renderer.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if sys.argv[1] == '-v':\n"
        f"    sys.stderr.buffer.write({version!r})\n"
        "else:\n"
        "    sys.stdout.buffer.write(b'P5\\n1 1\\n255\\n\\xff')\n"
        f"    sys.stderr.buffer.write({render_stderr!r})\n"
        f"    sys.exit({render_status})\n",
        encoding="utf-8",
    )
    renderer.chmod(0o755)
    return {**os.environ, "PATH": str(build)}


@pytest.mark.parametrize("render_status", [0, 1])
def test_renderer_page_stderr_is_an_error(build, render_status):
    env = renderer_env(build, b"pdftoppm version 1.2\n", b"private diagnostic\n", render_status)
    assert_write_failure(build, "ERROR evidence: pdftoppm reported errors", env=env)


@pytest.mark.parametrize("version", [b"", b"vendor tool 1.2\n", b"pdftoppm version \xff\n"])
def test_renderer_requires_recognised_version(build, version):
    env = renderer_env(build, version)
    assert_write_failure(build, "ERROR evidence: pdftoppm version unrecognised", env=env)


def test_renderer_version_suffix_is_rejected_without_echo(build):
    env = renderer_env(build, b"pdftoppm version 1.2 private figure name\n")
    assert_write_failure(build, "ERROR evidence: pdftoppm version unrecognised", env=env)


def raw_checks(build, text):
    (build / "patent" / f"{STEM}-checks.json").write_text(text, encoding="utf-8")


GOOD_VIEW = '{"fig":1,"crossings":0,"exploded":false,"labels":["10","12"]}'


@pytest.mark.parametrize("text", [
    f'{{"views":[{GOOD_VIEW}]}}',
    f'{{"moved":1,"views":[{GOOD_VIEW}]}}',
    '{"moved":false,"views":[{"fig":1,"crossings":0,"exploded":"yes","labels":[]}]}',
    '{"moved":false,"views":[{"fig":1,"crossings":0,"exploded":false,"labels":"10"}]}',
    '{"moved":false,"views":[{"fig":1,"crossings":0,"exploded":false,"labels":["012"]}]}',
    '{"moved":false,"views":[{"fig":1,"crossings":0,"exploded":false,"labels":["10","10"]}]}',
    f'{{"moved":false,"extra":1,"views":[{GOOD_VIEW}]}}',
    '{"moved":false,"views":[{"fig":1,"crossings":0,"exploded":false,"labels":[],"x":1}]}',
], ids=["no-moved", "moved-int", "exploded-str", "labels-not-list", "labels-noncanonical",
        "labels-duplicate", "extra-top-key", "extra-view-key"])
def test_invalid_checks_shapes(build, text):
    raw_checks(build, text)
    assert_write_failure(build, "ERROR evidence: invalid checks JSON")


def test_label_not_in_map(build):
    write_checks(build, views=[view(labels=("10", "12", "99", "11"))])
    assert_write_failure(build, "FAIL evidence: labels: FIG 1 labels numeral 11 not in the numerals map")


def test_moved_without_exploded_view(build):
    write_checks(build, moved=True)
    assert_write_failure(build, "FAIL evidence: exploded: parts move but no exploded view")


def test_exploded_view_lacks_numeral(build):
    write_checks(build, moved=True, views=[view(), view(2, exploded=True, labels=("10",))])
    assert_write_failure(build, "FAIL evidence: exploded: FIG 2 lacks numerals 12")


def test_moved_with_complete_exploded_view(build):
    write_checks(build, moved=True, views=[view(), view(2, exploded=True)])
    manifest = write_manifest(build)
    check(build, manifest, "PASS evidence:")


def test_exploded_without_movement(build):
    write_checks(build, views=[view(), view(2, exploded=True)])
    assert_write_failure(build, "FAIL evidence: exploded: FIG 2 is exploded but no parts move")


CANONICAL = b'{"10":"private-part-a","12":"private-part-b"}'


def tracked_check(build, manifest, path, prefix):
    return check(build, manifest, prefix, "--tracked-numerals", path)


def test_tracked_numerals_canonical(build):
    manifest = write_manifest(build)
    tracked = build / "tracked.json"
    tracked.write_bytes(CANONICAL)
    assert tomllib.loads(manifest.read_text(encoding="utf-8"))["hashes"]["numerals"] == (
        sha256(CANONICAL).hexdigest()
    )
    tracked_check(build, manifest, tracked, "PASS evidence:")


def test_tracked_numerals_pretty_differs(build):
    manifest = write_manifest(build)
    tracked = build / "tracked.json"
    tracked.write_text(json.dumps(json.loads(CANONICAL), indent=1), encoding="utf-8")
    assert tracked_check(build, manifest, tracked, "FAIL evidence:") == (
        "FAIL evidence: numerals: tracked numerals.json differs from the build"
    )


def test_tracked_numerals_edit_with_matching_manifest_still_fails(build):
    manifest = write_manifest(build)
    edited = CANONICAL.replace(b"part-a", b"part-c")
    tracked = build / "tracked.json"
    tracked.write_bytes(edited)
    replace_manifest(manifest, sha256(CANONICAL).hexdigest(), sha256(edited).hexdigest())
    # The tracked file and manifest agree with each other, yet the rebuild decides.
    assert tracked_check(build, manifest, tracked, "FAIL evidence:") == (
        "FAIL evidence: numerals: tracked numerals.json differs from the build"
    )


def test_tracked_numerals_symlink_and_missing(build):
    manifest = write_manifest(build)
    target = build / "target.json"
    target.write_bytes(CANONICAL)
    link = build / "link.json"
    link.symlink_to(target)
    tracked_check(build, manifest, link, "ERROR evidence: symlinked tracked numerals")
    tracked_check(build, manifest, build / "absent.json", "ERROR evidence: missing tracked numerals")


def test_write_numerals_out(build):
    out = build.parent / "out.json"
    out.write_bytes(b"old")  # replaced atomically
    result = invoke("write", build, "--numerals-out", out)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert out.read_bytes() == CANONICAL
    assert not [p for p in build.parent.iterdir() if ".tmp-" in p.name]


def test_numerals_out_refuses_the_build_dir(build):
    checks = build / "patent" / f"{STEM}-checks.json"
    before = checks.read_bytes()
    result = invoke("write", build, "--numerals-out", checks)
    assert result.stdout.strip() == "ERROR evidence: numerals output is inside the build dir"
    assert checks.read_bytes() == before


def test_numerals_out_and_tracked_refuse_symlinked_folders(build):
    real = build.parent / "real"
    real.mkdir()
    linked = build.parent / "linked"
    linked.symlink_to(real)
    result = invoke("write", build, "--numerals-out", linked / "n.json")
    assert result.stdout.strip() == "ERROR evidence: numerals output path has a symlink"
    assert not (real / "n.json").exists()
    manifest = write_manifest(build)
    (real / "t.json").write_bytes(CANONICAL)
    tracked_check(build, manifest, linked / "t.json", "ERROR evidence: tracked numerals path has a symlink")


def test_numerals_out_refuses_a_fifo(build):
    fifo = build.parent / "fifo"
    os.mkfifo(fifo)
    result = invoke("write", build, "--numerals-out", fifo)
    assert result.stdout.strip() == "ERROR evidence: numerals output is not a regular file"
