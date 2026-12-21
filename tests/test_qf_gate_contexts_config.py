"""q96: the live config/qf-gate-contexts.txt lists a repo only if that repo really runs a QF gate.

Refinery runs only .gitea/workflows/ci.yml (`CI / *` contexts) and has no QF gate B until Stage 4 (PLAN.md freeze),
so it must not be listed: the weekly digest would print a fake "0 runs" for it.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/qf_weekly_digest.py"
REFINERY = "bill/Uncle-J-s-Refinery"


def load_digest():
    spec = importlib.util.spec_from_file_location("qf_weekly_digest_q96", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refinery_not_listed_without_its_own_qf_gate_workflow():
    repos = load_digest().gate_contexts(ROOT)
    assert repos is not None, "config/qf-gate-contexts.txt is missing"
    if not (ROOT / ".gitea/workflows/qf-gate.yml").exists():
        assert REFINERY not in repos, (
            "Refinery has no QF gate workflow, so it reports no `QF gate B / *` status; "
            "listing it makes the digest print a fake 0")


def test_digest_has_no_refinery_gate_row(monkeypatch):
    digest = load_digest()
    monkeypatch.setattr(digest, "gitea_settings", lambda root: ("http://127.0.0.1:9", "t"))
    no_tasks = {"workflow_runs": [], "total_count": 0}
    monkeypatch.setattr(digest, "gitea_get", lambda *args: no_tasks if "/actions/tasks?" in args[-1] else [])
    notes = []
    rows = digest.gate_runs(ROOT, 0, 1, notes)
    labels = [label for label, _ in rows]
    assert f"Gate runs ({REFINERY})" not in labels
    assert "Gate runs (bill/spore)" in labels
    assert not notes, notes
