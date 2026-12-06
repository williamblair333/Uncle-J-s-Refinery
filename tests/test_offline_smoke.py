import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts import offline_smoke


@pytest.fixture
def fake_server(tmp_path):
    script = tmp_path / "fake_mcp.py"
    script.write_text(textwrap.dedent("""
        import json
        import sys
        import time

        variant = sys.argv[1]
        if variant == "network":
            print(
                "ConnectionError: Max retries exceeded with url: https://huggingface.co",
                file=sys.stderr,
            )
        methods = iter(["initialize", "notifications/initialized", "tools/list", "tools/call"])
        tool = {"name": "fake_list_repos"}
        arguments = {}
        if variant == "schema":
            tool = {
                "name": "memory_search",
                "inputSchema": {"properties": {"text": {}, "limit": {}}},
            }
            arguments = {"text": "quality framework", "limit": 1}
        for line in sys.stdin:
            request = json.loads(line)
            method = request["method"]
            assert request["jsonrpc"] == "2.0"
            assert method == next(methods)
            if method == "initialize":
                assert request["params"]["protocolVersion"] == "2025-06-18"
                assert request["params"]["capabilities"] == {}
                if variant == "timeout":
                    time.sleep(100)
                result = {}
            elif method == "notifications/initialized":
                assert "id" not in request
                continue
            elif method == "tools/list":
                result = {"tools": [tool]}
            else:
                assert request["params"] == {"name": tool["name"], "arguments": arguments}
                result = {"isError": variant == "tool_error"}
            print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
    """))
    return script


@pytest.mark.parametrize("variant,passed,tool_count,error", [
    ("healthy", True, 1, None),
    ("tool_error", False, 1, "isError"),
    ("timeout", False, 0, "timeout waiting for initialize"),
    ("network", True, 1, None),
])
def test_check_server(fake_server, variant, passed, tool_count, error):
    result = offline_smoke.check_server(
        "jdocmunch", [sys.executable, str(fake_server), variant],
        "doc_list_repos", {}, 2, fake_server.parent,
    )
    assert result["passed"] is passed
    assert result["tools"] == tool_count
    assert result["seconds"] >= 0
    if error:
        assert error in result["error"]
    else:
        assert result["error"] is None
    assert result["network_attempts"] == ([
        "ConnectionError: Max retries exceeded with url: https://huggingface.co",
    ] if variant == "network" else [])


def test_injected_servers_json(fake_server, capsys):
    servers = {
        "memweave": (
            [sys.executable, str(fake_server), "schema"],
            "memory_search", {"query": "quality framework", "k": 1},
        ),
        "unused": (["missing-binary"], "unused", {}),
    }
    assert offline_smoke.main(
        ["--no-unshare", "--json", "--servers", "memweave"], servers=servers,
    ) == 0
    records = json.loads(capsys.readouterr().out)
    assert [record["name"] for record in records] == ["memweave"]
    assert records[0]["passed"]


def test_missing_unshare_exits_two(tmp_path):
    script = Path(offline_smoke.__file__).resolve()
    result = subprocess.run(
        [sys.executable, str(script)], env={"PATH": str(tmp_path)},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
    assert "unshare was not found on PATH" in result.stderr
    assert not result.stdout


def test_failed_unshare_exits_two(tmp_path):
    unshare = tmp_path / "unshare"
    unshare.write_text("#!/bin/sh\nexit 1\n")
    unshare.chmod(0o755)
    result = subprocess.run(
        [sys.executable, offline_smoke.__file__], env={"PATH": str(tmp_path)},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
    assert "unshare -rn or its child failed" in result.stderr
    assert not result.stdout


def test_ask_local_no_unshare(capsys):
    assert offline_smoke.main(["--no-unshare", "--servers", "ask_local", "--json"]) == 0
    records = json.loads(capsys.readouterr().out)
    assert len(records) == 1
    assert records[0]["name"] == "ask_local"
    assert records[0]["passed"] is True
    assert records[0]["error"] is None
    assert records[0]["tools"] >= 1


def test_ask_local_no_log_created(capsys):
    log_path = offline_smoke.ROOT / "state" / "ask_local.jsonl"
    before = log_path.stat().st_size if log_path.exists() else None
    assert offline_smoke.main(["--no-unshare", "--servers", "ask_local", "--json"]) == 0
    capsys.readouterr()
    if before is None:
        assert not log_path.exists()
    else:
        assert log_path.stat().st_size == before


def _unshare_available():
    try:
        return subprocess.run(
            ["unshare", "-rn", "true"],
            capture_output=True, timeout=5, check=False,
        ).returncode == 0
    except OSError:
        return False


def test_ask_local_namespace():
    if not _unshare_available():
        pytest.skip("unshare -rn true failed on this host")
    result = subprocess.run(
        [sys.executable, str(Path(offline_smoke.__file__).resolve()),
         "--servers", "ask_local", "--json"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0
    records = json.loads(result.stdout)
    assert len(records) == 1
    assert records[0]["name"] == "ask_local"
    assert records[0]["passed"] or records[0].get("skipped")
