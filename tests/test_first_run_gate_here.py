"""first_run_gate.py --here: the gate's checks in this throwaway CI container, no docker (QF q84)."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "features/product-quality/first_run_gate.py"


@pytest.fixture
def gate():
    spec = importlib.util.spec_from_file_location("first_run_gate_here", GATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def project(tmp_path, tool, run="sh tool.sh", install="echo made > made.txt"):
    out = tmp_path / "proj"
    out.mkdir()
    (out / "tool.sh").write_text(tool.replace("RESULT", str(tmp_path / "result.txt")))
    (out / "README.md").write_text(f"# demo\n\n    {install}\n")
    (out / "PRODUCT.md").write_text(
        "# demo\n\n```yaml\nverify:\n  image: debian:bookworm-slim\n  install:\n"
        f"    - {install}\n  run: {run}\n  expect:\n    - stdout_contains: \"count ok\"\n"
        f"    - file: {tmp_path}/result.txt\n    - exit_code: 0\n```\n")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "c1"]):
        subprocess.run(["git", "-C", str(out), *args], check=True)
    return out


@pytest.mark.parametrize("environ, dockerenv, reason", [
    ({}, True, "FIRST_RUN_GATE_THROWAWAY=1"),
    ({"FIRST_RUN_GATE_THROWAWAY": "1"}, True, "CI=true"),
    ({"FIRST_RUN_GATE_THROWAWAY": "1", "CI": "true"}, False, "/.dockerenv"),
])
def test_here_refuses_outside_a_ci_container(gate, tmp_path, environ, dockerenv, reason):
    marker = tmp_path / ".dockerenv"
    if dockerenv:
        marker.touch()
    assert reason in gate.throwaway_refusal(environ, marker)


def test_here_allowed_only_with_all_three(gate, tmp_path):
    marker = tmp_path / ".dockerenv"
    marker.touch()
    assert gate.throwaway_refusal({"FIRST_RUN_GATE_THROWAWAY": "1", "CI": "true"}, marker) is None


def test_here_passes_on_a_copy_and_leaves_the_checkout_alone(gate, tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "throwaway_refusal", lambda: None)
    proj = project(tmp_path, "cat made.txt && printf 'count %s\\n' ok && echo done > RESULT\n")
    report = gate.gate(proj, here=True)
    assert report["state"] == gate.STATE_PASS, report["failures"]
    assert report["mode"] == "here" and [s["stage"] for s in report["stages"]] == ["install", "core_task"]
    assert any(w["kind"] == "image_differs" for w in report["warnings"])
    assert not (proj / "made.txt").exists()


def test_here_fails_a_broken_core_task(gate, tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "throwaway_refusal", lambda: None)
    report = gate.gate(project(tmp_path, "echo nothing useful\n"), here=True)
    assert report["state"] == gate.STATE_FAIL
    assert {f["kind"] for f in report["failures"]} == {"stdout_contains", "file"}


def test_here_uses_committed_files_only(gate, tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "throwaway_refusal", lambda: None)
    proj = project(tmp_path, "test ! -e local-only.txt && printf 'count %s\\n' ok && echo done > RESULT\n")
    (proj / "local-only.txt").write_text("not committed")
    assert gate.gate(proj, here=True)["state"] == gate.STATE_PASS


def test_cli_here_outside_ci_is_blocked(tmp_path):
    proj = project(tmp_path, "printf 'count %s\\n' ok\n")
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "FIRST_RUN_GATE_THROWAWAY")}
    result = subprocess.run([sys.executable, str(GATE), "--here", str(proj)], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 2 and "FIRST_RUN_GATE_THROWAWAY" in result.stderr
    assert not (proj / "made.txt").exists()
