"""install.sh offers model-fit as an opt-in step: default no, shortlist only, never fatal."""
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INSTALL = (REPO / "install.sh").read_text()


def _block() -> str:
    start = INSTALL.index("# model-fit: shortlist local LLMs")
    end = INSTALL.index("\nfi\n", start) + 4
    return INSTALL[start:end]


def test_prompt_defaults_to_no():
    assert 'prompt_yes_no "Pick a local LLM' in _block()
    assert '"${MODEL_FIT:-n}"' in _block()


def test_skipped_by_skip_optional_and_shortlist_only():
    block = _block()
    assert "(( ! SKIP_OPTIONAL ))" in block
    assert re.search(r'scripts/model_fit\.py" --no-bench \|\| _mf_rc=\$\?', block)


def test_usage_header_documents_model_fit():
    assert "MODEL_FIT=y ./install.sh" in INSTALL.split("set -euo pipefail")[0]


def _run_block(tmp_path, model_fit, rc):
    """Run the block under set -euo pipefail with stub helpers and a fake model_fit.py."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "model_fit.py").write_text(
        f"import sys\nprint('ran', sys.argv[1:])\nsys.exit({rc})\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python").symlink_to(sys.executable)
    script = textwrap.dedent("""\
        set -euo pipefail
        SKIP_OPTIONAL=0
        STACK_ROOT="$1"; VENV_BIN="$1/bin"
        ok() { echo "OK $*"; }
        warn() { echo "WARN $1 | $2"; }
        prompt_yes_no() { [[ "$2" == y ]]; }
        """) + _block() + "echo END\n"
    env = {k: v for k, v in os.environ.items() if k != "MODEL_FIT"}
    if model_fit is not None:
        env["MODEL_FIT"] = model_fit
    return subprocess.run(["bash", "-c", script, "x", str(tmp_path)],
                          capture_output=True, text=True, env=env)


def test_default_skips(tmp_path):
    p = _run_block(tmp_path, None, 0)
    assert p.returncode == 0 and "ran" not in p.stdout and "END" in p.stdout


def test_yes_runs_and_reports(tmp_path):
    p = _run_block(tmp_path, "y", 0)
    assert "ran ['--no-bench']" in p.stdout and "OK model-fit report" in p.stdout


def test_failure_never_aborts_install(tmp_path):
    for rc, msg in ((1, "no model fits"), (2, "failed (rc 2)")):
        d = tmp_path / str(rc)
        d.mkdir()
        p = _run_block(d, "y", rc)
        assert p.returncode == 0 and msg in p.stdout and "END" in p.stdout
