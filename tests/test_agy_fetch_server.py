"""The web server agy's jobs get stays connected inside the jail (see bench/incident-controls.md).

HANDOFF: "2026-11-07 — agy jobs run in an empty root"
Cause never found: agy read something that wasn't JSON from the server and dropped it, so that job had no web access.
This starts the same command in the same jail and fails if the server prints anything else or dies. It needs the
package in the jail's own cache, so it runs only where agy has been used.
"""

import os
import selectors
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests._bwrap import bwrap_unusable_reason

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "features" / "antigravity")]
from offline_smoke import MCPClient  # noqa: E402
from sync_mcp import AGY_EXTRA  # noqa: E402

JAIL = str(REPO / "features" / "antigravity" / "agy-jail")
FETCH = AGY_EXTRA["fetch"]


@pytest.mark.skipif(bwrap_unusable_reason() is not None, reason="needs a working bubblewrap")
def test_fetch_server_stays_connected_in_the_jail(tmp_path):
    if not shutil.which(FETCH["command"]):
        pytest.skip("uv is not installed here")
    command = [JAIL, str(tmp_path), "env", "UV_OFFLINE=1", FETCH["command"], *FETCH["args"]]
    cached = subprocess.run([*command, "--help"], capture_output=True, text=True, timeout=60)
    if cached.returncode:
        absent = ("No such file", "network was disabled", "agy-jail:")
        assert any(reason in cached.stderr for reason in absent), cached.stderr
        pytest.skip("the fetch server isn't in the jail's cache here")
    with (tmp_path / "stderr").open("w") as err, selectors.DefaultSelector() as selector, \
            subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                             env=dict(os.environ)) as process:
        try:
            # MCPClient raises when the server closes, or prints a line that isn't JSON.
            client = MCPClient(process, selector, time.monotonic() + 60)
            client.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                          "clientInfo": {"name": "test", "version": "0"}})
            client.send("notifications/initialized")
            refused = client.request("tools/call", {"name": "fetch", "arguments": {"url": "http://127.0.0.1:9/"}})
            assert refused.get("isError"), refused
            assert [t["name"] for t in client.request("tools/list")["tools"]] == ["fetch"]
            assert process.poll() is None
        finally:
            process.kill()
