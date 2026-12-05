import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest


REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "sudo_handoff_report.py"


@pytest.fixture
def report(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("sudo_handoff_report", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(role, text, **fields):
    return {"type": role, "message": {"content": [{"type": "text", "text": text}]}, **fields}


def transcript(tmp_path, *entries):
    path = tmp_path / "project-a" / "session-a.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in entries), encoding="utf-8")
    return path


@pytest.mark.parametrize(("message", "category"), [
    ("Run this:\n```sh\nsudo bash /tmp/claude-1000/x/scratchpad/read-logs.sh\n```", "tmp"),
    ("sudo cp /opt/proj/repo/council/x.sh /root/x.sh", "gitignored"),
    ("Run `sudo -u root bash /opt/scratchpad/x.sh`.", "scratchpad"),
    ("doas dd of=/dev/example if=$HOME/.cache/image", "cache"),
    ("su -c 'bash /var/tmp/x.sh'", "tmp"),
    ("pkexec /tmp/x.py", "tmp"),
    ("~~~sh\nSCRIPT=/tmp/x.sh\nsudo $SCRIPT\n~~~", "tmp"),
    ("sudo systemctl restart foo", None),
    ("  > sudo bash /tmp/x.sh", None),
    ("Don't run sudo bash /tmp/x.sh", None),
    ("Do not run `sudo bash /tmp/x.sh`.", None),
    ("```sh\nS=/tmp/a\nsudo bash $S/b.sh\n```", "tmp"),
    ("```sh\nS=/tmp/a\n```\nsudo bash ${S}/b.sh", None),
])
def test_replay_commands(report, tmp_path, capsys, message, category):
    transcript(tmp_path, entry("user", "go"), entry("assistant", message))
    assert report.main(["replay", "--days", "14", "--projects-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "Total hits: " + ("1" if category else "0") in output
    if category:
        assert f"project-a  session-a  {category}  excused=no" in output
        assert f"  {category}: 1" in output
        assert "  project-a: 1" in output
    assert "sudo bash" not in output


@pytest.mark.parametrize(("proof", "reason"), [
    ("Run `sha256sum /tmp/x.sh` and expect " + "a" * 64, "sha256sum for source"),
    ("review sha256: " + "b" * 64, "review sha256"),
    ("sha256sum /tmp/x.sh.other\n" + "c" * 64, None),
])
def test_review_proof(report, tmp_path, capsys, proof, reason):
    transcript(tmp_path, entry("user", "go"),
               entry("assistant", "sudo bash /tmp/x.sh\n" + proof))
    assert report.main(["replay", "--projects-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    if reason:
        assert f"excused=yes ({reason})" in output
        assert "Total unexcused: 0" in output
    else:
        assert "excused=no" in output
        assert "Total unexcused: 1" in output


def test_final_assistant_text_per_turn(report, tmp_path, capsys):
    transcript(
        tmp_path,
        entry("user", "first"),
        entry("assistant", "sudo bash /tmp/intermediate.sh"),
        entry("assistant", "Done."),
        entry("user", "second"),
        entry("assistant", "sudo bash /tmp/final.sh"),
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
        entry("user", "third"),
        entry("assistant", "sudo bash /tmp/another-final.sh"),
    )
    assert report.main(["replay", "--projects-dir", str(tmp_path), "--show-excerpts"]) == 0
    output = capsys.readouterr().out
    assert "Total hits: 2" in output
    assert "/tmp/intermediate.sh" not in output
    assert "/tmp/final.sh" in output
    assert "/tmp/another-final.sh" in output


def test_replay_window(report, tmp_path, capsys):
    path = transcript(tmp_path, entry("user", "old"), entry("assistant", "sudo bash /tmp/old.sh",
                                                          timestamp="2000-01-01T00:00:00Z"))
    assert report.main(["replay", "--projects-dir", str(tmp_path)]) == 0
    assert "Total hits: 0" in capsys.readouterr().out
    path.write_text(json.dumps(entry("assistant", "sudo bash /tmp/old.sh")), encoding="utf-8")
    old = time.time() - 15 * 86400
    os.utime(path, (old, old))
    assert report.main(["replay", "--days", "14", "--projects-dir", str(tmp_path)]) == 0
    assert "Total hits: 0" in capsys.readouterr().out


def test_out_refuses_unignored_path(report, tmp_path, capsys):
    if shutil.which("git") is None:
        pytest.skip("git is required for the output path check")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    output = tmp_path / "report.txt"
    args = ["replay", "--projects-dir", str(tmp_path), "--out"]
    assert report.main(args + [str(output)]) == 2
    assert "Refused" in capsys.readouterr().err
    assert not output.exists()
    ignored = tmp_path / "ignored.txt"
    assert report.main(args + [str(ignored)]) == 0
    assert "Total hits: 0" in ignored.read_text(encoding="utf-8")


def test_mask(report):
    digest = "a" * 64
    token = "b" * 40
    masked = report.mask(f"sha256 {digest} sha256sum: {digest} {token}")
    assert masked.count(digest) == 2
    assert token not in masked
    assert "[masked]" in masked


def test_excerpt_is_masked_before_truncation(report, tmp_path, capsys):
    token = "ghp_" + "A" * 24
    transcript(tmp_path, entry("user", "go"),
               entry("assistant", f"sudo bash /tmp/x.sh {token} " + "z" * 200))
    assert report.main(["replay", "--projects-dir", str(tmp_path), "--show-excerpts"]) == 0
    excerpt = capsys.readouterr().out.splitlines()[0].split("  ")[-1]
    assert len(excerpt) == 160
    assert "[masked]" in excerpt
    assert token not in excerpt
