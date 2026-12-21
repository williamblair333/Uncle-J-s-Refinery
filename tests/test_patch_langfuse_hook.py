"""scripts/patch_langfuse_hook.py: the memory patches keep the hook's line numbering and
never leave a half-written or unparsable hook behind."""
import importlib.util
import json
import os
import random
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("patch_langfuse_hook",
                                              ROOT / "scripts" / "patch_langfuse_hook.py")
plh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plh)

# The parts of upstream langfuse_hook.py the patches anchor on (claude-code-langfuse-template).
FIXTURE = '''import json
import os
import sys
import socket
from pathlib import Path


def find_latest(latest_file: Path) -> str:
    first_line = latest_file.read_text().split("\\n")[0]
    return first_line


def find_modified(transcript_file: Path) -> str:
    first_line = transcript_file.read_text().split("\\n")[0]
    return first_line


def process(transcript_file: Path, last_line: int) -> list:
    lines = transcript_file.read_text().strip().split("\\n")
    total_lines = len(lines)
    out = []
    for i in range(last_line, total_lines):
        try:
            out.append(json.loads(lines[i]))
        except json.JSONDecodeError:
            continue
    return [total_lines, out]
'''


def helpers():
    ns = {}
    exec(plh.HELPERS, ns)
    return ns


CASES = [
    "", "\n", "\n\n  \n", '{"a":1}', '{"a":1}\n', '{"a":1}\n{"b":2}\n',
    '\n\n{"a":1}\n{"b":2}\n\n\n', '  {"a":1}  \n\n{"b":2}  \n  \n', '{"a":1}\n  \n{"b":2}',
    '{"a":1}\r\n{"b":2}\r\n', '\t{"a":1}\n\n\n{"b":2}\t\n',
]


@pytest.mark.parametrize("text", CASES)
def test_tail_lines_matches_strip_split(tmp_path, text):
    p = tmp_path / "t.jsonl"
    p.write_bytes(text.encode())
    old = p.read_text().strip().split("\n")
    tail_cls = helpers()["_TailLines"]
    for start in range(0, len(old) + 2):
        tail = tail_cls(p, start)
        assert len(tail) == len(old), (text, start)
        for i in range(start, len(old)):
            assert tail[i] == old[i], (text, start, i)


def test_tail_lines_random(tmp_path):
    rnd = random.Random(7)
    tail_cls = helpers()["_TailLines"]
    p = tmp_path / "r.jsonl"
    for _ in range(300):
        parts = [rnd.choice(["", " ", "\t", '{"x":1}', ' {"y":2} ', "\r"]) for _ in range(rnd.randint(0, 8))]
        text = "\n".join(parts) + rnd.choice(["", "\n", "\n\n"])
        p.write_text(text)
        old = p.read_text().strip().split("\n")
        start = rnd.randint(0, len(old))
        tail = tail_cls(p, start)
        assert len(tail) == len(old)
        assert [tail[i] for i in range(start, len(old))] == old[start:]


def test_first_line_matches(tmp_path):
    first = helpers()["_first_line"]
    for text in ["", "\n", '{"a":1}\n{"b":2}', '{"a":1}\r\nrest', "only"]:
        p = tmp_path / "f.jsonl"
        p.write_bytes(text.encode())
        assert first(p) == p.read_text().split("\n")[0]


def test_patch_fixture_and_behaviour_unchanged(tmp_path):
    hook = tmp_path / "langfuse_hook.py"
    hook.write_text(FIXTURE)
    hook.chmod(0o755)
    data = tmp_path / "s.jsonl"
    data.write_text("".join(json.dumps({"n": i}) + "\n" for i in range(50)) + "\n")

    before = {}
    exec(FIXTURE, before)
    assert plh.main([str(hook)]) == 0
    patched = hook.read_text()
    assert 'read_text().split("\\n")[0]' not in patched
    assert 'read_text().strip().split' not in patched
    assert hook.stat().st_mode & 0o777 == 0o755
    after = {}
    exec(patched, after)
    for last in (0, 10, 49, 50, 60):
        assert after["process"](data, last) == before["process"](data, last)
    assert after["find_modified"](data) == before["find_modified"](data)

    assert plh.main([str(hook)]) == 0          # re-run: no-op, still valid
    assert hook.read_text() == patched


def test_missing_anchor_fails_and_leaves_file(tmp_path, capsys):
    hook = tmp_path / "langfuse_hook.py"
    text = FIXTURE.replace('.strip().split("\\n")', '.splitlines()')
    hook.write_text(text)
    assert plh.main([str(hook)]) == 1
    assert hook.read_text() == text
    assert "patch 4" in capsys.readouterr().err


def test_no_temp_files_left(tmp_path):
    hook = tmp_path / "langfuse_hook.py"
    hook.write_text(FIXTURE)
    plh.main([str(hook)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["langfuse_hook.py"]


TEMPLATE = ROOT / "claude-code-langfuse-template" / "hooks" / "langfuse_hook.py"
MAIN_TEMPLATE = Path("/opt/proj/Uncle-J-s-Refinery/claude-code-langfuse-template/hooks/langfuse_hook.py")


# os.access, not Path.exists(): exists() raises when a parent folder is closed to this account.
@pytest.mark.skipif(not any(os.access(p, os.R_OK) for p in (TEMPLATE, MAIN_TEMPLATE)),
                    reason=f"upstream template missing or unreadable: {TEMPLATE}, {MAIN_TEMPLATE}")
def test_real_template_patches_cleanly(tmp_path):
    src = TEMPLATE if os.access(TEMPLATE, os.R_OK) else MAIN_TEMPLATE
    hook = tmp_path / "langfuse_hook.py"
    shutil.copy(src, hook)
    assert plh.main([str(hook)]) == 0
    patched = hook.read_text()
    assert 'read_text().split("\\n")[0]' not in patched
    assert 'transcript_file.read_text()' not in patched   # PERMISSION_EVENTS_FILE is small; left
    compile(patched, str(hook), "exec")
