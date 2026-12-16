"""speech_guard: projects speak through qf-voice or qf-alert.sh, never spd-say/espeak directly."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts/speech_guard.py"


def make_repo(root: Path, name: str, files: dict[str, str]) -> Path:
    repo = root / name
    repo.mkdir(parents=True)
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    return repo


def guard(root: Path, repos: list[str], allow: str = "", *args: str):
    repos_file = root / "repos.txt"
    repos_file.write_text("# test list\n" + "\n".join(f"{r}   # note" for r in repos) + "\n")
    allow_file = root / "allow.txt"
    allow_file.write_text("# allow\n" + allow)
    return subprocess.run(
        [sys.executable, str(GUARD), "--root", str(root), "--repos-file", str(repos_file),
         "--allow-file", str(allow_file), *args],
        capture_output=True, text=True, timeout=60,
    )


@pytest.mark.parametrize("line", [
    'spd-say -- "build failed"\n',
    'if ok; then espeak "done"; fi\n',
    'msg=$(timeout 5 espeak-ng hi)\n',
    'voice=$(command -v spd-say)\n',
    'echo hi | festival --tts\n',
    'exec pw-play /tmp/a.wav\n',
])
def test_shell_command_use_is_flagged(tmp_path, line):
    make_repo(tmp_path, "proj", {"scripts/run.sh": "#!/bin/bash\n" + line})
    result = guard(tmp_path, ["proj"])
    assert result.returncode == 1, result.stdout + result.stderr
    assert "proj:scripts/run.sh:2:" in result.stdout


@pytest.mark.parametrize("line", [
    'subprocess.run(["spd-say", text])\n',
    "shutil.which('espeak')\n",
    'os.system("paplay /tmp/x.wav")\n',
])
def test_python_argv_use_is_flagged(tmp_path, line):
    make_repo(tmp_path, "proj", {"app/speak.py": "import os\n" + line})
    result = guard(tmp_path, ["proj"])
    assert result.returncode == 1, result.stdout + result.stderr
    assert "proj:app/speak.py:2:" in result.stdout


def test_prose_and_comments_do_not_trip(tmp_path):
    make_repo(tmp_path, "proj", {
        "extractor/br.py": (
            "_VALID_URL = r'https?://(?:www\\.)?festival\\.example/(?P<id>\\d+)'\n"
            "'title': 'Rock am Ring festival highlights',\n"
            "'description': 'The festival opens; espeak and aplay are mentioned in prose only',\n"
            "# spd-say is not used here\n"
        ),
        "notes.sh": "# never call spd-say directly\necho 'use qf-voice, not espeak'\n",
        "README.md": "spd-say -- hi\n",
    })
    result = guard(tmp_path, ["proj"])
    assert result.returncode == 0, result.stdout
    assert "OK" in result.stdout


def test_allowlist_by_repo_and_by_file(tmp_path):
    make_repo(tmp_path, "speaker", {"worker.py": 'shutil.which("spd-say")\n'})
    make_repo(tmp_path, "alerts", {"scripts/qf-alert.sh": "voice=$(command -v spd-say)\n",
                                   "scripts/other.sh": "spd-say hi\n"})
    result = guard(tmp_path, ["speaker", "alerts"], "speaker   # the speaker itself\nalerts:scripts/qf-alert.sh\n")
    assert result.returncode == 1
    assert "alerts:scripts/other.sh:1:" in result.stdout
    assert "alerts:scripts/qf-alert.sh" not in result.stdout and "speaker:" not in result.stdout


def test_test_files_may_stub_speech_programs(tmp_path):
    make_repo(tmp_path, "proj", {"tests/test_alert.py": 'stub(tmp_path, "spd-say")\n',
                                 "pkg/voice_test.py": 'stub("espeak")\n', "test/run.sh": "spd-say hi\n"})
    assert guard(tmp_path, ["proj"]).returncode == 0


def test_missing_repo_is_named_not_silent(tmp_path):
    make_repo(tmp_path, "proj", {"a.sh": "echo ok\n"})
    result = guard(tmp_path, ["proj", "gone"])
    assert result.returncode == 0
    assert "skipped 1 repo(s) not on this host: gone" in result.stdout


@pytest.mark.parametrize("bad", ["../etc", "a/b"])
def test_bad_repo_name_is_an_error(tmp_path, bad):
    assert guard(tmp_path, [bad]).returncode == 2


def test_untracked_files_are_ignored(tmp_path):
    repo = make_repo(tmp_path, "proj", {"a.sh": "echo ok\n"})
    (repo / "scratch.sh").write_text("spd-say hi\n")
    assert guard(tmp_path, ["proj"]).returncode == 0


def test_real_allowlist_covers_the_known_speakers():
    allow = (ROOT / "config/speech-guard-allow.txt").read_text()
    entries = {line.split("#", 1)[0].strip() for line in allow.splitlines()} - {""}
    assert entries == {"qf-voice", "Uncle-J-s-Refinery:scripts/qf-alert.sh"}


def test_refinery_itself_is_clean():
    """CI has only this checkout: the guard runs on it with the real allowlist."""
    result = subprocess.run(
        [sys.executable, str(GUARD), "--repo-path", str(ROOT), "--name", "Uncle-J-s-Refinery"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout


def test_doctor_check_reports_a_hit(tmp_path):
    make_repo(tmp_path, "proj", {"run.sh": "spd-say hi\n"})
    (tmp_path / "repos.txt").write_text("proj\n")
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(tmp_path / "claude"),
           "SPEECH_GUARD_ROOT": str(tmp_path), "SPEECH_GUARD_REPOS_FILE": str(tmp_path / "repos.txt")}
    result = subprocess.run(["bash", str(ROOT / "scripts/refinery-doctor.sh"), "--check", "speech-guard"],
                            env=env, capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert result.returncode == 1 and "MIGRATION AVAILABLE" in result.stderr
    assert "proj:run.sh:1:" in result.stderr
