"""dream.sh must not read a Langfuse failure as "no new traces" and move its last-run time on."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parent.parent
DREAM_SH = REPO / "features" / "dreaming" / "dream.sh"
LAST_RUN = "2026-12-01T00:00:00Z"

# Behaves like curl for one answer: with --fail an HTTP error prints no body and exits 22.
FAKE_CURL = """#!/usr/bin/env bash
if [ -n "${FAKE_CURL_RC:-}" ]; then echo "curl: ($FAKE_CURL_RC) could not connect" >&2; exit "$FAKE_CURL_RC"; fi
if [ "$FAKE_HTTP" -ge 400 ]; then
    for a in "$@"; do
        if [ "$a" = --fail ]; then echo "curl: (22) returned error: $FAKE_HTTP" >&2; exit 22; fi
    done
fi
printf '%s' "$FAKE_BODY"
"""


def _run(tmp_path: Path, **answer: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    state = tmp_path / "stack" / "state"
    state.mkdir(parents=True)
    (state / "dreaming-last-run.txt").write_text(LAST_RUN + "\n")
    home = tmp_path / "home"
    fake_bin = home / ".local" / "bin"  # dream.sh puts this first on PATH
    fake_bin.mkdir(parents=True)
    for name, text in (("curl", FAKE_CURL), ("claude", "#!/usr/bin/env bash\nexit 99\n")):
        (fake_bin / name).write_text(text)
        (fake_bin / name).chmod(0o755)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "DREAM_STACK_ROOT": str(tmp_path / "stack"),
        "DREAM_PYTHON": sys.executable,
        "LANGFUSE_HOST": "http://langfuse.invalid",
        "LANGFUSE_PUBLIC_KEY": "pk-test",
        "LANGFUSE_SECRET_KEY": "sk-test",
        "FAKE_HTTP": "200",
        "FAKE_BODY": "",
        **answer,
    }
    res = subprocess.run(["bash", str(DREAM_SH)], env=env, capture_output=True, text=True, timeout=60)
    return res, state


@pytest.mark.parametrize(
    "answer",
    [
        {"FAKE_CURL_RC": "7"},
        {"FAKE_HTTP": "401", "FAKE_BODY": '{"message": "Invalid credentials"}'},
        {"FAKE_HTTP": "502", "FAKE_BODY": "<html>Bad gateway</html>"},
        {"FAKE_BODY": "<html>Starting up</html>"},
        {"FAKE_BODY": ""},
        {"FAKE_BODY": '{"message": "no list here"}'},
        {"FAKE_BODY": '{"data": null}'},
        {"FAKE_BODY": '{"data": {}}'},
        {"FAKE_BODY": "[]"},
    ],
)
def test_failed_query_keeps_the_last_run_time(tmp_path: Path, answer: dict[str, str]) -> None:
    res, state = _run(tmp_path, **answer)
    assert res.returncode == 2, res.stdout + res.stderr
    assert "Langfuse query failed" in res.stderr
    assert "No new traces" not in res.stdout
    assert (state / "dreaming-last-run.txt").read_text().strip() == LAST_RUN
    log = (state / "dreaming.log").read_text()
    assert "last-run not advanced" in log
    assert "sk-test" not in log + res.stderr


def test_an_empty_list_is_no_new_traces(tmp_path: Path) -> None:
    res, state = _run(tmp_path, FAKE_BODY='{"data": []}')
    assert res.returncode == 0, res.stderr
    assert "No new traces" in res.stdout
    assert (state / "dreaming-last-run.txt").read_text().strip() > LAST_RUN
