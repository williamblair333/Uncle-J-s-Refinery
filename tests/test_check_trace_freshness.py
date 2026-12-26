"""scripts/check_trace_freshness.py and healthcheck.sh's check_trace_freshness: telemetry that stopped is said so.

Incident of 2026-05-27: the trace API refused the keys. The health step for it ran only with --full.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STUBS = "".join(f'{name}() {{ echo "{name.upper()} $*"; }}\n' for name in ("ok", "na", "warn", "hint")) + "step() { :; }\n"
HOUR = 3600


@pytest.fixture
def langfuse():
    """A Langfuse on this machine that gives the answer the test sets, and only to the right keys."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            right = "Basic " + base64.b64encode(b"pk:sk").decode()
            good = self.headers.get("Authorization") == right and self.path == "/api/public/traces?limit=1"
            self.send_response(self.server.status if good else 401)
            self.end_headers()
            self.wfile.write(self.server.body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.status, server.body = 200, b'{"data": []}'
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def home(tmp_path, langfuse):
    (tmp_path / "repo/scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/check_trace_freshness.py", tmp_path / "repo/scripts")
    (tmp_path / ".claude/projects/p").mkdir(parents=True)
    settings(tmp_path, langfuse)
    return tmp_path


def settings(home, server, **change):
    env = {"LANGFUSE_HOST": f"http://127.0.0.1:{server.server_port}/", "LANGFUSE_PUBLIC_KEY": "pk",
           "LANGFUSE_SECRET_KEY": "sk", **change}
    (home / ".claude/settings.json").write_text(json.dumps({"env": env}))


def session(home, hours_ago, name="s"):
    path = home / f".claude/projects/p/{name}.jsonl"
    path.write_text("{}\n")
    then = time.time() - hours_ago * HOUR
    os.utime(path, (then, then))


def trace(server, hours_ago):
    then = datetime.fromtimestamp(time.time() - hours_ago * HOUR, timezone.utc)
    server.body = json.dumps({"data": [{"timestamp": then.strftime("%Y-%m-%dT%H:%M:%S.000Z")}]}).encode()


def env(home):
    return {**{k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}, "HOME": str(home)}


def report(home):
    return subprocess.run([sys.executable, str(home / "repo/scripts/check_trace_freshness.py")], text=True, check=True,
                          capture_output=True, timeout=20, env=env(home)).stdout.strip()


def health(home):
    text = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_trace_freshness\(\) {\n.*?^}\n", text, re.S | re.M).group(0)
    script = f"set -uo pipefail\nREPO_ROOT='{home}/repo'\n{STUBS}{func}\ncheck_trace_freshness"
    return subprocess.run(["bash", "-c", script], text=True, check=True, capture_output=True, timeout=20,
                          env=env(home)).stdout.splitlines()


def test_traces_that_stopped_while_sessions_went_on_are_said_so(home, langfuse):
    trace(langfuse, 30)
    session(home, 0)
    assert report(home).startswith("WARN the newest trace is from ")


@pytest.mark.parametrize("trace_age, session_age", [(0, 0), (20, 0), (24 * 30, 24 * 30), (0, 50)])
def test_traces_that_keep_up_or_a_pc_that_was_off_are_fine(home, langfuse, trace_age, session_age):
    trace(langfuse, trace_age)
    session(home, session_age)
    assert report(home).startswith("OK newest trace ")


def test_the_newest_session_counts(home, langfuse):
    trace(langfuse, 100)
    session(home, 0, "a")
    session(home, 100, "b")
    assert report(home).startswith("WARN ")


def test_refused_keys_are_said_so(home, langfuse):
    settings(home, langfuse, LANGFUSE_SECRET_KEY="old")
    trace(langfuse, 0)
    session(home, 0)
    assert report(home) == "WARN Langfuse refuses the configured keys (HTTP 401), so no trace arrives"


@pytest.mark.parametrize("status, body, said", [
    (500, b"", "answered HTTP 500"), (200, b'{"data": []}', "holds no trace"), (200, b"<html>", "form this check can't read"),
    (200, b'{"data": [{}]}', "form this check can't read"), (200, b"[]", "form this check can't read"),
])
def test_an_answer_without_a_trace_is_never_ok(home, langfuse, status, body, said):
    langfuse.status, langfuse.body = status, body
    session(home, 0)
    out = report(home)
    assert out.startswith("WARN ") and said in out


def test_nothing_to_compare_is_not_a_finding(home, langfuse):
    trace(langfuse, 100)
    assert report(home) == "NA no Claude session here yet"
    session(home, 0)
    langfuse.shutdown()
    langfuse.server_close()
    assert report(home).startswith("NA Langfuse didn't answer")
    (home / ".claude/settings.json").write_text("{}")
    assert report(home) == "NA Langfuse not configured"
    (home / ".claude/settings.json").unlink()
    assert report(home) == "NA Langfuse not configured"


def test_a_missing_key_is_said_so(home, langfuse):
    settings(home, langfuse, LANGFUSE_SECRET_KEY="")
    assert report(home).startswith("WARN Langfuse is only partly configured")


def test_health_says_what_the_check_says(home, langfuse):
    trace(langfuse, 30)
    session(home, 0)
    out = health(home)
    assert out[0].startswith("WARN the newest trace") and out[1].startswith("HINT ") and len(out) == 2
    trace(langfuse, 0)
    assert [line[:16] for line in health(home)] == ["OK newest trace "]
    (home / ".claude/settings.json").unlink()
    assert health(home) == ["NA Langfuse not configured"]


@pytest.mark.parametrize("text", ["raise SystemExit(3)\n", "print('odd')\n", ""])
def test_health_does_not_call_a_broken_check_all_well(home, text):
    (home / "repo/scripts/check_trace_freshness.py").write_text(text)
    assert [line[:4] for line in health(home)] == ["WARN", "HINT"]


def test_every_health_run_does_the_check():
    """Not only --full: a call inside an `if` is indented."""
    assert re.search(r"^check_trace_freshness$", (ROOT / "healthcheck.sh").read_text(encoding="utf-8"), re.M)
