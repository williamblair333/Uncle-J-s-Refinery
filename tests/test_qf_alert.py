"""scripts/qf-alert.sh: one Telegram message, creds loaded by the script, token never on argv, stdout or the log.

A stub `curl` on PATH records its argv, the -K config it reads from stdin and the request body, then answers with an
HTTP code (or a curl exit code). The stack root is a temp dir with a fake .env (QF_ALERT_ROOT), so no network and no
real credentials. The stub refuses to "send" unless it was called with -q and -K -, so dropping either fails a test.
"""
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import time
import wave

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "qf-alert.sh"
TOKEN = "123456:AAbb_cc-DD"
CHAT = "-1009876"
GOOD_ENV = f"OTHER=x\nTELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=\"{CHAT}\"\n"


def make(tmp_path, code="200", env_text=GOOD_ENV, curl_exit=0):
    root = tmp_path / "root"
    (root / "state").mkdir(parents=True)
    (root / ".env").write_text(env_text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rec = tmp_path / "rec"
    rec.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(f"""#!/bin/bash
printf '%s\\n' "$@" > {rec}/argv
[ "$1" = -q ] || {{ echo "stub: -q must come first" >&2; exit 99; }}
k=0; prev=""; for a in "$@"; do [ "$prev" = -K ] && [ "$a" = - ] && k=1; prev=$a; done
[ $k = 1 ] || {{ echo "stub: no -K -" >&2; exit 98; }}
cat > {rec}/stdin
prev=""
for a in "$@"; do [ "$prev" = --data-binary ] && cat "${{a#@}}" > {rec}/body; prev=$a; done
[ {curl_exit} = 0 ] || exit {curl_exit}
printf '{code}'
""")
    curl.chmod(0o755)
    env = dict(os.environ, QF_ALERT_ROOT=str(root), PATH=f"{bin_dir}:{os.environ['PATH']}", QF_ALERT_VOICE="0")
    return root, rec, env


def run(env, *args, bash=("bash",)):
    return subprocess.run([*bash, str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)


def test_sends_and_logs_without_leaking_the_token(tmp_path):
    root, rec, env = make(tmp_path)
    r = run(env, "C6 needs you:\nbash x.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "SENT"
    assert (rec / "stdin").read_text() == f'url = "https://api.telegram.org/bot{TOKEN}/sendMessage"\n'
    argv = (rec / "argv").read_text()
    assert TOKEN not in argv and CHAT not in argv
    body = json.loads((rec / "body").read_text())
    assert body["chat_id"] == CHAT and body["text"] == "C6 needs you:\nbash x.sh"
    log = (root / "state" / "qf-alert.log").read_text()
    assert log.endswith("\tSENT\t200\tC6 needs you: bash x.sh\tvoice=off\n")
    assert r.stderr == ""
    for out in (r.stdout, r.stderr, log):
        assert TOKEN not in out and CHAT not in out


def test_bash_x_does_not_trace_the_token(tmp_path):
    root, _, env = make(tmp_path)
    r = run(env, "hi", bash=("bash", "-x"))
    assert r.returncode == 0
    assert TOKEN not in r.stderr and TOKEN not in r.stdout
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tSENT\t200\thi\tvoice=off\n")


def test_env_forms_export_crlf_and_last_wins(tmp_path):
    env_text = (f"TELEGRAM_CHAT_ID=111\r\nexport TELEGRAM_BOT_TOKEN='{TOKEN}'\r\n"
                f"TELEGRAM_CHAT_ID={CHAT}\r\n")
    root, rec, env = make(tmp_path, env_text=env_text)
    assert run(env, "hi").returncode == 0
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tSENT\t200\thi\tvoice=off\n")
    assert json.loads((rec / "body").read_text())["chat_id"] == CHAT


def test_http_error_is_fail_and_logged(tmp_path):
    root, _, env = make(tmp_path, code="401")
    r = run(env, "hello")
    assert r.returncode == 1 and r.stdout.startswith("FAIL")
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tFAIL\t401\thello\tvoice=off\n")


def test_network_failure_reports_the_curl_code(tmp_path):
    root, _, env = make(tmp_path, curl_exit=7)
    r = run(env, "hello")
    assert r.returncode == 1 and "curl exit 7" in r.stdout
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tFAIL\tcurl-7\thello\tvoice=off\n")


@pytest.mark.parametrize("arg", ["--help", "-h"])
def test_an_option_prints_usage_and_sends_nothing(tmp_path, arg):
    root, rec, env = make(tmp_path)
    spoken = tmp_path / "spoken"
    for name in ("qf-voice", "pw-play", "spd-say"):
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\ntouch {spoken}\n")
        (tmp_path / "bin" / name).chmod(0o755)
    env.update(QF_ALERT_VOICE="1", QF_ALERT_QUIET="off")
    r = run(env, arg)
    time.sleep(0.3)      # speech runs in the background
    assert r.returncode == 2 and r.stdout == "" and r.stderr.startswith("usage: qf-alert.sh")
    assert not spoken.exists() and not (rec / "argv").exists()
    assert not (root / "state" / "qf-alert.log").exists()


def test_a_dash_inside_the_text_is_sent(tmp_path):
    _, rec, env = make(tmp_path)
    assert run(env, "backup --help - done").returncode == 0
    assert json.loads((rec / "body").read_text())["text"] == "backup --help - done"


def test_missing_creds_fail_without_calling_curl(tmp_path):
    root, rec, env = make(tmp_path, env_text="OTHER=1\n")
    r = run(env, "hello")
    assert r.returncode == 1 and "missing" in r.stdout
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tFAIL\t-\thello\tvoice=off\n")
    assert not (rec / "argv").exists()


@pytest.mark.parametrize("token_line", ['TELEGRAM_BOT_TOKEN=123:abc"\n', 'TELEGRAM_BOT_TOKEN=123:a b\n',
                                        'TELEGRAM_BOT_TOKEN=123:abc\nurl = "http://evil"\n'.replace("\n", "\\n", 1)])
def test_malformed_token_refused(tmp_path, token_line):
    root, rec, env = make(tmp_path, env_text=token_line + f"TELEGRAM_CHAT_ID={CHAT}\n")
    r = run(env, "hello")
    assert r.returncode == 1 and "format" in r.stdout
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tFAIL\t-\thello\tvoice=off\n")
    assert not (rec / "argv").exists()


def test_sent_stays_sent_when_the_log_is_unwritable(tmp_path):
    root, _, env = make(tmp_path)
    state = root / "state"
    state.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        r = run(env, "hello")
    finally:
        state.chmod(0o755)
    assert r.returncode == 0 and r.stdout.strip() == "SENT"
    assert r.stderr == ""


def test_test_root_outside_tmp_is_refused(tmp_path):
    root, rec, env = make(tmp_path)
    env["QF_ALERT_ROOT"] = "/opt"
    r = run(env, "hello")
    assert r.returncode == 1 and "for tests" in r.stdout
    assert not (rec / "argv").exists()
    assert not (root / "state" / "qf-alert.log").exists()


@pytest.mark.parametrize("args", [[], [""], ["a", "b"], ["--repeat"], ["--repeat", ""], ["--repeat", "a", "b"],
                                  ["--repeat", "--help"], ["a", "--repeat"]])
def test_usage(tmp_path, args):
    _, _, env = make(tmp_path)
    assert run(env, *args).returncode == 2


def test_long_text_is_cut(tmp_path):
    root, rec, env = make(tmp_path)
    assert run(env, "x" * 5000).returncode == 0
    assert len(json.loads((rec / "body").read_text())["text"]) == 4001
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")


def voice_env(tmp_path, env):
    # Keep curl from make(), and expose only the system commands the tests need.
    # In particular, a locally installed qf-voice must not take over the fallback test.
    system_bin = tmp_path / "system-bin"
    system_bin.mkdir()
    for name in ("bash", "awk", "cat", "date", "dirname", "env", "mkdir",
                 "mv", "python3", "sleep", "timeout", "tr"):
        (system_bin / name).symlink_to(shutil.which(name))
    env["PATH"] = f"{tmp_path / 'bin'}:{system_bin}"
    env["HOME"] = str(tmp_path)
    env["QF_VOICE_CONFIG"] = str(tmp_path / "config.toml")
    env["QF_ALERT_VOICE"] = "1"
    env.pop("QF_ALERT_QUIET", None)
    env["QF_ALERT_HOUR"] = "12"   # midday: outside the default 22-07 quiet window, whatever the real clock says


@pytest.mark.parametrize("quiet,hour,speaks", [
    (None, "21", True), (None, "22", False), (None, "23", False), (None, "00", False),
    (None, "06", False), (None, "07", True), (None, "12", True),        # default 22-07 wraps midnight
    ("09-17", "08", True), ("09-17", "09", False), ("09-17", "16", False), ("09-17", "17", True),  # no wrap
    ("off", "23", True), ("", "03", True),                               # disabled
    ("bogus", "23", False), ("bogus", "12", True),                       # malformed -> default 22-07
    ("05-05", "05", True),                                               # empty window
])
def test_quiet_hours(tmp_path, quiet, hour, speaks):
    """No speech inside the quiet window; Telegram is sent either way."""
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    env["QF_ALERT_HOUR"] = hour
    if quiet is None:
        env.pop("QF_ALERT_QUIET", None)
    else:
        env["QF_ALERT_QUIET"] = quiet
    argv = voice_stub(tmp_path, "qf-voice")
    r = run(env, "night alert")
    assert r.returncode == 0 and r.stdout.strip() == "SENT"
    assert r.stderr == ""
    if speaks:
        assert_queued(root, argv, "night alert")
    else:
        assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")
        time.sleep(0.5)
        assert not argv.exists()


@pytest.mark.parametrize("rc,word,speaks", [
    (0, "quiet", False),      # qf-voice says quiet
    (1, "speaking", True),    # qf-voice says speaking, even at 23:00
    (2, "", False),           # config error -> local 22-07 rule -> quiet at 23:00
    (1, "", False),           # a crash (exit 1, no word) is not "speaking" -> local rule -> quiet
])
def test_quiet_hours_come_from_qf_voice_config(tmp_path, rc, word, speaks):
    """With QF_ALERT_QUIET and QF_ALERT_HOUR unset, qf-voice --quiet-now decides when its exit code and word agree."""
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    del env["QF_ALERT_HOUR"]
    argv = voice_stub(tmp_path, "qf-voice", quiet_rc=rc, quiet_word=word)
    fake_date(tmp_path, "23")
    r = run(env, "config alert")
    assert r.returncode == 0 and r.stdout.strip() == "SENT"
    assert r.stderr == ""
    if speaks:
        assert_queued(root, argv, "config alert")
    else:
        assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")
        time.sleep(0.5)
        assert not argv.exists()


def test_qf_alert_quiet_overrides_qf_voice(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    del env["QF_ALERT_HOUR"]  # without this the qf-voice probe is skipped anyway and the test proves nothing
    env["QF_ALERT_QUIET"] = "off"
    argv = voice_stub(tmp_path, "qf-voice", quiet_rc=0, quiet_word="quiet")  # qf-voice says quiet; override wins
    fake_date(tmp_path, "23")
    r = run(env, "override alert")
    assert r.returncode == 0
    assert r.stderr == ""
    assert_queued(root, argv, "override alert")


def fake_date(tmp_path, hour):
    stub = tmp_path / "bin" / "date"
    stub.write_text(f"#!/bin/bash\n[ \"$1\" = +%H ] && {{ echo {hour}; exit; }}\nexec /usr/bin/date \"$@\"\n")
    stub.chmod(0o755)


def voice_stub(tmp_path, name, *, slow=False, quiet_rc=None, quiet_word=""):
    stub = tmp_path / "bin" / name
    argv = tmp_path / f"{name}.argv"
    pending = shlex.quote(str(argv.with_suffix(".pending")))
    environ = shlex.quote(str(tmp_path / f"{name}.env"))
    quiet = "" if quiet_rc is None else (
        f'[ "$1" = --quiet-now ] && {{ printf %s {shlex.quote(quiet_word)}; exit {quiet_rc}; }}\n')
    capture = "" if name != "pw-play" else f"echo call >> {shlex.quote(str(tmp_path / 'calls'))}\n"
    stub.write_text(f"""#!/bin/bash
{quiet}{capture}env > {environ}
printf '%s\\n' "$@" > {pending}
mv {pending} {shlex.quote(str(argv))}
""" + (f"while [ -e {shlex.quote(str(tmp_path / 'talking'))} ]; do sleep 0.1; done\n" if slow else ""))
    stub.chmod(0o755)
    return argv


def read_voice_argv(argv):
    deadline = time.monotonic() + 3
    while not argv.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert argv.exists(), f"{argv.name} was not recorded within 3 seconds"
    return argv.read_text().splitlines()


def assert_queued(root, argv, text):
    log = (root / "state" / "qf-alert.log").read_text()
    match = re.search(r"\tvoice=qf-voice-queued id=([A-Za-z0-9_-]{1,32})\n\Z", log)
    assert match, log
    assert read_voice_argv(argv) == ["--id", match[1], "--", text]


def test_qf_voice_gets_alert_without_telegram_credentials(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    env.update(TELEGRAM_BOT_TOKEN=TOKEN, TELEGRAM_CHAT_ID=CHAT)
    argv = voice_stub(tmp_path, "qf-voice")
    text = "C6 needs you: bash x.sh"
    r = run(env, text)
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert_queued(root, argv, text)
    environ = (tmp_path / "qf-voice.env").read_text()
    assert TOKEN not in environ and CHAT not in environ
    assert "TELEGRAM_BOT_TOKEN=" not in environ and "TELEGRAM_CHAT_ID=" not in environ


def setup_clip(tmp_path, env, source="default"):
    if source == "default":
        clip = tmp_path / ".local/share/qf-voice/fallback-alert.wav"
        clip.parent.mkdir(parents=True)
    else:
        clip = tmp_path / "spike alert.wav"
        if source == "home-config":
            del env["QF_VOICE_CONFIG"]
            config = tmp_path / ".config/qf-voice/config.toml"
            config.parent.mkdir(parents=True)
        else:
            config = pathlib.Path(env["QF_VOICE_CONFIG"])
        config.write_text(f'fallback_clip = "{clip}"\n')
    with wave.open(str(clip), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(160))
    return clip


@pytest.mark.parametrize("source", ["default", "config", "home-config"])
def test_spike_clip(tmp_path, source):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    clip = setup_clip(tmp_path, env, source)
    player = voice_stub(tmp_path, "pw-play")
    speech = voice_stub(tmp_path, "spd-say")
    r = run(env, "hello")
    assert r.returncode == 0 and r.stdout == "SENT\n" and not r.stderr
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=spike-clip\n")
    assert read_voice_argv(player) == [str(clip)]
    time.sleep(0.5)
    assert (tmp_path / "calls").read_text() == "call\n"
    assert not speech.exists()


@pytest.mark.parametrize("case,reason", [
    ("missing", "clip-missing"),
    ("junk", "clip-invalid"),
    ("directory", "clip-invalid"),
    ("4MiB", "clip-invalid"),
])
def test_spike_clip_rejected(tmp_path, case, reason):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    clip = setup_clip(tmp_path, env, "config")
    if case == "4MiB":
        with clip.open("r+b") as stream:
            stream.truncate(4 * 1024 * 1024)  # Still readable by wave, exactly at the excluded limit.
    elif case == "junk":
        clip.write_bytes(b"RIFF\x00\xff\x00\x00WAVE")
    else:
        clip.unlink()
        if case == "directory":
            clip.mkdir()
    voice_stub(tmp_path, "pw-play")
    speech = voice_stub(tmp_path, "spd-say")
    r = run(env, "hello")
    assert r.returncode == 0 and r.stdout == "SENT\n" and not r.stderr
    assert read_voice_argv(speech) == ["--", "hello"]
    assert not (tmp_path / "calls").exists()
    assert (root / "state" / "qf-alert.log").read_text().endswith(f"\tvoice=spd-say reason={reason}\n")


def test_quiet_hours_with_spike_clip(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    setup_clip(tmp_path, env)
    env["QF_ALERT_HOUR"] = "23"
    voice_stub(tmp_path, "pw-play")
    speech = voice_stub(tmp_path, "spd-say")
    r = run(env, "night alert")
    assert r.returncode == 0 and r.stdout == "SENT\n" and not r.stderr
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")
    time.sleep(0.5)
    assert not (tmp_path / "calls").exists() and not speech.exists()


@pytest.mark.parametrize("text", ["hello", "x" * 301])
def test_spd_say_fallback(tmp_path, text):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    setup_clip(tmp_path, env)
    argv = voice_stub(tmp_path, "spd-say")
    r = run(env, text)
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=spd-say reason=no-pw-play\n")
    assert read_voice_argv(argv) == ["--", text[:300]]


def test_spd_say_fallback_preserves_merged_output(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    argv = voice_stub(tmp_path, "spd-say")
    r = subprocess.run(
        ["bash", str(SCRIPT), "hello"], env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=30,
    )
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=spd-say reason=no-pw-play\n")
    assert read_voice_argv(argv) == ["--", "hello"]


def test_quiet_hours_with_only_spd_say(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    env["QF_ALERT_HOUR"] = "23"
    argv = voice_stub(tmp_path, "spd-say")
    r = run(env, "night alert")
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")
    time.sleep(0.5)
    assert not argv.exists()


def test_no_voice_backend_on_path(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    r = run(env, "hello")
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=none\n")


@pytest.mark.parametrize("setting", [None, "0"])
def test_voice_disabled(tmp_path, setting):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    if setting is None:
        env.pop("QF_ALERT_VOICE")
    else:
        env["QF_ALERT_VOICE"] = setting
    primary = voice_stub(tmp_path, "qf-voice")
    fallback = voice_stub(tmp_path, "spd-say")
    r = run(env, "hello")
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert (root / "state" / "qf-alert.log").read_text().endswith("\tvoice=off\n")
    time.sleep(0.5)
    assert not primary.exists() and not fallback.exists()


def test_voice_runs_when_telegram_credentials_are_missing(tmp_path):
    root, _, env = make(tmp_path, env_text="")
    voice_env(tmp_path, env)
    argv = voice_stub(tmp_path, "qf-voice")
    r = run(env, "hello")
    assert r.returncode == 1 and r.stdout.startswith("FAIL")
    assert "\tFAIL\t-\thello\tvoice=" in (root / "state" / "qf-alert.log").read_text()
    assert_queued(root, argv, "hello")


def test_voice_does_not_delay_alert(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    argv = voice_stub(tmp_path, "qf-voice", slow=True)
    (tmp_path / "talking").touch()
    started = time.monotonic()
    r = run(env, "hello")
    assert time.monotonic() - started < 3
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert r.stderr == ""
    assert_queued(root, argv, "hello")
    (tmp_path / "talking").unlink()  # the voice ends here, so the test leaves nothing running


def flaky(tmp_path, results):
    """A stub curl that gives one result per call ("35" = curl exit code, "http 200" = answer); the last one repeats."""
    root, rec, env = make(tmp_path)
    (tmp_path / "results").write_text("\n".join(results) + "\n")
    curl = tmp_path / "bin" / "curl"
    curl.write_text(f"""#!/bin/bash
printf '%s\\n' "$*" >> {rec}/calls
cat >> {rec}/stdin
prev=""; for a in "$@"; do [ "$prev" = --data-binary ] && {{ cat "${{a#@}}"; echo; }} >> {rec}/bodies; prev=$a; done
n=$(wc -l < {rec}/calls); r=$(sed -n "${{n}}p" {tmp_path}/results); [ -n "$r" ] || r=$(tail -n 1 {tmp_path}/results)
case "$r" in http*) printf '%s' "${{r#http }}" ;; *) printf 000; exit "$r" ;; esac
""")
    env["QF_ALERT_RETRY_WAIT"] = "0"
    return root, rec, env


@pytest.mark.parametrize("code", ["6", "7", "35"])
def test_a_failed_connection_is_tried_again(tmp_path, code):
    root, rec, env = flaky(tmp_path, [code, code, "http 200"])
    r = run(env, "hello")
    assert (r.returncode, r.stdout.strip(), r.stderr) == (0, "SENT", "")
    calls = (rec / "calls").read_text()
    assert len(calls.splitlines()) == 3 and TOKEN not in calls
    assert (rec / "stdin").read_text().count(TOKEN) == 3
    assert [json.loads(b)["text"] for b in (rec / "bodies").read_text().splitlines()] == ["hello"] * 3
    log = (root / "state" / "qf-alert.log").read_text()
    assert log.count("\n") == 1 and "\tSENT\t200\thello\t" in log


def test_retries_stop_after_three_tries(tmp_path):
    root, rec, env = flaky(tmp_path, ["35"])
    r = run(env, "hello")
    assert r.returncode == 1 and "curl exit 35" in r.stdout
    assert len((rec / "calls").read_text().splitlines()) == 3
    log = (root / "state" / "qf-alert.log").read_text()
    assert log.count("\n") == 1 and "\tFAIL\tcurl-35\t" in log


def test_no_retry_starts_late(tmp_path):
    """dream-pull.sh kills an alert after 30 s, so a try may not start late and run past that."""
    _, rec, env = flaky(tmp_path, ["35"])
    env["QF_ALERT_RETRY_WAIT"] = "6"
    assert run(env, "hello").returncode == 1
    assert len((rec / "calls").read_text().splitlines()) == 2


@pytest.mark.parametrize("result", ["28", "52", "56", "60", "http 401", "http 500"])
def test_no_retry_when_telegram_may_have_the_message_or_a_retry_cannot_help(tmp_path, result):
    _, rec, env = flaky(tmp_path, [result, "http 200"])
    assert run(env, "hello").returncode == 1
    assert len((rec / "calls").read_text().splitlines()) == 1


REPEAT_USAGE = "Usage: qf-voice {--check | --ack ID | --ack-last | [--repeat] [--id ID] [--] TEXT}"


def usage_stub(tmp_path, usage):
    """A qf-voice that answers --help like the real one (usage on stderr, exit 2) and records any other call."""
    argv = voice_stub(tmp_path, "qf-voice")
    stub = tmp_path / "bin/qf-voice"
    stub.write_text(stub.read_text().replace(
        "#!/bin/bash\n", f'#!/bin/bash\n[ "$1" = --help ] && {{ echo {shlex.quote(usage)} >&2; exit 2; }}\n', 1))
    return argv


def test_repeat_is_passed_on_and_says_how_to_stop_it(tmp_path):
    root, rec, env = make(tmp_path)
    voice_env(tmp_path, env)
    argv = usage_stub(tmp_path, REPEAT_USAGE)
    r = run(env, "--repeat", "please approve")
    log = (root / "state/qf-alert.log").read_text()
    match = re.search(r"\tvoice=qf-voice-queued id=([A-Za-z0-9_-]{1,32}) repeat=on\n\Z", log)
    assert match, log
    assert r.returncode == 0 and r.stdout == f"SENT\nIt repeats. Stop it with: qf-voice --ack {match[1]}\n"
    assert read_voice_argv(argv) == ["--repeat", "--id", match[1], "--", "please approve"]
    assert json.loads((rec / "body").read_text())["text"] == "please approve"


def test_a_qf_voice_that_cannot_repeat_still_speaks_once(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    argv = usage_stub(tmp_path, "Usage: qf-voice [--id ID] [--] TEXT")
    r = run(env, "--repeat", "please approve")
    assert r.returncode == 0 and r.stdout == "SENT\n"
    assert read_voice_argv(argv)[0] == "--id"
    assert (root / "state/qf-alert.log").read_text().endswith(" repeat=unsupported\n")


def test_repeat_in_quiet_hours_is_silent_and_promises_nothing(tmp_path):
    root, _, env = make(tmp_path)
    voice_env(tmp_path, env)
    env.update(QF_ALERT_QUIET="22-07", QF_ALERT_HOUR="23")
    argv = usage_stub(tmp_path, REPEAT_USAGE)
    r = run(env, "--repeat", "please approve")
    time.sleep(0.3)      # speech runs in the background
    assert r.returncode == 0 and r.stdout == "SENT\n" and not argv.exists()
    assert (root / "state/qf-alert.log").read_text().endswith("\tvoice=off\n")


def test_a_repeat_can_be_stopped_when_telegram_fails(tmp_path):
    _, _, env = make(tmp_path, code="500")
    voice_env(tmp_path, env)
    usage_stub(tmp_path, REPEAT_USAGE)
    r = run(env, "--repeat", "please approve")
    assert r.returncode == 1 and "Stop it with: qf-voice --ack " in r.stdout
