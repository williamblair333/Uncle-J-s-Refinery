"""global-skills/paste-ready/paste_ready.py: drafts become clean files, one per field."""
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "global-skills" / "paste-ready" / "paste_ready.py"

EMAIL = """\
**Subject:** The \u201ckitchen\u201d tap

  Hi Ren\u00e9e,

  The kitchen tap has been dripping since Monday, and I\u2019ve already
  tightened it once. Could you send a plumber this week? I\u2019m home on
  Thursday and Friday.

  Best,
  William
"""


@pytest.fixture
def run(tmp_path):
    def go(text, *args, name="tap", rc=0, **env):
        p = subprocess.run([sys.executable, str(SCRIPT), name, *args], input=text.encode(),
                           capture_output=True, timeout=20,
                           env={**os.environ, "PASTE_READY_DIR": str(tmp_path / "out"), **env})
        assert p.returncode == rc, p.stderr.decode()
        go.out, go.err = p.stdout.decode(), p.stderr.decode()
        return {f.name: f.read_text() for f in sorted((tmp_path / "out").glob("*"))}
    return go


def test_email_gives_two_clean_files(run):
    assert run(EMAIL) == {
        "tap-subject.txt": 'The "kitchen" tap',
        "tap-body.txt": "Hi Ren\u00e9e,\n\n"
                        "The kitchen tap has been dripping since Monday, and I've already tightened "
                        "it once. Could you send a plumber this week? I'm home on Thursday and "
                        "Friday.\n\nBest,\nWilliam",
    }
    assert "kept special characters: \u00e9" in run.out


def test_form_fields(run):
    files = run("=== Title\nLine drops\n=== What happened?\nEvery evening.\n", name="isp")
    assert files == {"isp-title.txt": "Line drops", "isp-what-happened.txt": "Every evening."}


def test_markdown_goes_and_lists_stay(run):
    text = ("## Plan\n\n* **first** `item`\n* second, see [docs](https://a.example/x)\n"
            "1. *third*\n\n> quoted\n\n```\ncode\n```\n")
    assert run(text)["tap-body.txt"] == (
        "Plan\n\n- first item\n- second, see docs (https://a.example/x)\n1. third\n\nquoted\n\ncode")


@pytest.mark.parametrize("text", ["2 * 3 * 4 = 24", "a**b**c", "__init__.py and snake_case_name",
                                  "5\u201310 days \u2014 na\u00efve \u20ac5"])
def test_real_characters_survive(run, text):
    assert run(text)["tap-body.txt"] == text


def test_wrapped_list_item_is_joined(run):
    text = ("- the first item is long enough that it had to be wrapped\n"
            "  onto a second line\n- the second item\n")
    assert run(text)["tap-body.txt"] == (
        "- the first item is long enough that it had to be wrapped onto a second line\n- the second item")


def test_number_at_a_wrap_is_not_a_list_item(run):
    text = ("  To set it up, follow the steps for the bot in section 10 or\n"
            "  13. The rest is optional.\n")
    assert run(text)["tap-body.txt"] == (
        "To set it up, follow the steps for the bot in section 10 or 13. The rest is optional.")


def test_indented_list_loses_only_the_shared_indent(run):
    assert run("  1. one\n     - inner\n  2. two\n")["tap-body.txt"] == "1. one\n   - inner\n2. two"


def test_keep_lines(run):
    text = "x" * 40 + " " + "y" * 20 + "\nshort"
    assert run(text, "--keep-lines")["tap-body.txt"] == text


def test_invisible_characters_and_colour_codes_go(run):
    assert run("a\u00a0b\u200bc \x1b[31mred\x1b[0m\r\nd\x07")["tap-body.txt"] == "a bc red\nd"


def test_files_are_private_and_stay_in_the_folder(run, tmp_path):
    files = run("hello", name="../../Etc/\u00c9vil name")
    assert list(files) == ["etc-evil-name-body.txt"]
    assert stat.S_IMODE((tmp_path / "out").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "out" / "etc-evil-name-body.txt").stat().st_mode) == 0o600


def test_second_draft_keeps_the_first(run):
    run("one")
    assert run("two") == {"tap-body.txt": "one", "tap-2-body.txt": "two"}


@pytest.mark.parametrize("text", ["", "Subject: only\n", "=== a\nx\n=== A\ny\n", "stray\n=== a\nx\n"])
def test_bad_input_writes_nothing(run, text):
    assert run(text, rc=2) == {}
    assert run.err


def test_no_copy_program(run):
    run("hello", PATH="/nonexistent")
    assert "no copy program found" in run.out


def test_long_input_is_quick(run):
    start = time.monotonic()
    run("*a [b " * 40_000 + "\n" + "word " * 40_000)
    assert time.monotonic() - start < 5
