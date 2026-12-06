from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/self_check_yield.py"
PROMPT = "Self-check before stopping"
CANARY = "PRIVATE_REPLY_CANARY_842"


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


@pytest.fixture
def projects(tmp_path):
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    old = now - timedelta(days=20)

    def entry(kind, content, when=now):
        return {"type": kind, "timestamp": when.isoformat(), "message": {"content": content}}

    root = tmp_path / "projects"
    write_jsonl(root / "z-project/z.jsonl", [
        entry("user", PROMPT),
        entry("assistant", [{"type": "tool_use", "text": "ignored"}]),
        entry("assistant", " "),
        entry("assistant", f"Checked: nothing to correct. {CANARY}"),
        entry("user", PROMPT),
        entry("assistant", f"{CANARY} " + "x" * 600 + "BEYOND_PREVIEW"),
        entry("user", PROMPT, old),
        entry("assistant", CANARY),
        entry("user", PROMPT),
        entry("assistant", CANARY, old),
    ])
    write_jsonl(root / "a-project/a.jsonl", [
        entry("user", [{"type": "text", "text": PROMPT}]),
        entry("assistant", [{"type": "text", "text": CANARY}]),
        entry("user", PROMPT),
        entry("assistant", f"{CANARY}\nChecked: nothing to correct."),
    ])
    stale = root / "a-project/stale.jsonl"
    write_jsonl(stale, [entry("user", PROMPT), entry("assistant", CANARY)])
    os.utime(stale, (old.timestamp(), old.timestamp()))
    return root


def run(root, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        capture_output=True, text=True, check=True, timeout=15,
    ).stdout


def test_counts_and_private_preview(projects):
    output = run(projects, "--days", "14")
    assert output.splitlines()[:3] == [
        "Population: 4", "Nothing to correct: 2", "Other replies: 2",
    ]
    assert CANARY not in output
    assert "z-project" not in output
    assert "stale.jsonl" not in output
    shown = run(projects, "--show")
    assert CANARY in shown
    assert "z-project" in shown
    assert "BEYOND_PREVIEW" not in shown
    assert len(next(line for line in shown.splitlines() if line.startswith(f"{CANARY} x"))) == 600
    help_text = " ".join(run(projects, "--help").split())
    assert "private transcript text and must not be pasted into cloud tools" in help_text


def test_sample_is_sorted_then_seeded(projects):
    ids = ["a.jsonl:1", "a.jsonl:3", "z.jsonl:3", "z.jsonl:5"]

    def sample(seed):
        return run(projects, "--seed", str(seed), "--sample", "2").splitlines()[4:]

    assert sample(1) == sample(1) == random.Random(1).sample(ids, 2)
    assert sample(2) != sample(1)


def test_yield_counts_only_sampled_verdicts(projects, tmp_path):
    labels = tmp_path / "labels.jsonl"
    write_jsonl(labels, [
        {"id": "a.jsonl:1", "verdict": "true"},
        {"id": "a.jsonl:3", "verdict": "false"},
        {"id": "z.jsonl:3", "verdict": "unclear"},
        {"id": "stale.jsonl:1", "verdict": "true"},
    ])
    output = run(projects, "--labels", str(labels))
    assert "Labels: 1 true, 1 false, 1 unclear, 1 unlabelled" in output
    assert "Yield: 1/2 = 50.0%" in output
    assert CANARY not in output
    assert "Yield: N/A (0 scored)" in run(projects, "--sample", "0", "--labels", str(labels))
