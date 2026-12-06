#!/usr/bin/env python3
"""Check the core stdio MCP servers in a fresh network namespace."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parent.parent
SERVERS = {
    "jcodemunch": ([".venv/bin/jcodemunch-mcp"], "list_repos", {}),
    "jdocmunch": ([".venv/bin/jdocmunch-mcp"], "doc_list_repos", {}),
    "memweave": (
        [".venv-memweave/bin/python", "scripts/memweave/mw_mcp.py"],
        "memory_search",
        {"query": "quality framework", "k": 1},
    ),
    "ask_local": (
        [".venv/bin/python", "scripts/ask_local/server.py"],
        "ask_local",
        {"prompt": "Reply with STUB-OK."},
    ),
}
# Failure signatures only. A bare URL is not an attempt: both munch servers print a startup banner with their
# GitHub link (first real run, 2026-12-05), which a plain https?:// pattern flagged as phoning home.
NETWORK_ATTEMPT = re.compile(
    r"Connection(?:Error| refused)|Name or service not known|"
    r"Temporary failure in name resolution|getaddrinfo|Max retries|"
    r"huggingface|urllib3|socket\.gaierror|Network is unreachable",
    re.IGNORECASE,
)


class MCPClient:
    def __init__(self, process, selector, deadline):
        self.process = process
        self.selector = selector
        self.deadline = deadline
        self.buffer = bytearray()
        self.request_id = 0
        selector.register(process.stdout, selectors.EVENT_READ)

    def send(self, method, params=None, request_id=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if request_id is not None:
            message["id"] = request_id
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method, params=None):
        self.request_id += 1
        self.send(method, params, self.request_id)
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"timeout waiting for {method}")
            end = self.buffer.find(b"\n")
            if end == -1:
                if not self.selector.select(remaining):
                    raise TimeoutError(f"timeout waiting for {method}")
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    raise ValueError(f"server closed stdout while waiting for {method}")
                self.buffer.extend(chunk)
                continue

            line = self.buffer[:end]
            del self.buffer[:end + 1]
            reply = json.loads(line)
            if reply.get("id") != self.request_id or "method" in reply:
                continue
            if reply.get("jsonrpc") != "2.0":
                raise ValueError(f"{method} returned an invalid JSON-RPC version")
            if "error" in reply or not isinstance(reply.get("result"), dict):
                raise ValueError(f"{method} failed: {reply.get('error', 'missing result')}")
            return reply["result"]


def call_arguments(tool, args):
    if tool["name"] != "memory_search":
        return args
    properties = tool.get("inputSchema", {}).get("properties", {})
    if not properties:
        return args
    adapted = {}
    for name, aliases in {
        "query": ("query", "q", "text", "search_query"),
        "k": ("k", "top_k", "limit", "n_results", "max_results"),
    }.items():
        for alias in aliases:
            if alias in properties:
                adapted[alias] = args[name]
                break
    return adapted


def check_server(name, argv, call, args, timeout, cwd, env=None, expect=None):
    """Run one MCP session and return a JSON-serializable record."""
    start = time.monotonic()
    record = {"name": name, "passed": False, "tools": 0, "error": None}
    proc_env = {**os.environ, **env} if env is not None else None
    with tempfile.TemporaryFile() as stderr, selectors.DefaultSelector() as selector:
        try:
            with subprocess.Popen(
                argv, cwd=cwd, env=proc_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=stderr, start_new_session=True,
            ) as process:
                try:
                    client = MCPClient(process, selector, start + timeout)
                    client.request("initialize", {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "offline-smoke", "version": "1.0"},
                    })
                    client.send("notifications/initialized")
                    tools = client.request("tools/list")["tools"]
                    if not isinstance(tools, list) or not tools:
                        raise ValueError("tools/list returned no tools")
                    record["tools"] = len(tools)
                    tool = next((tool for tool in tools if tool["name"] == call), None)
                    if tool is None and call == "doc_list_repos":
                        tool = next(
                            (tool for tool in tools if tool["name"].endswith("list_repos")),
                            None,
                        )
                    if tool is None:
                        raise ValueError(f"tool not found: {call}")
                    result = client.request("tools/call", {
                        "name": tool["name"], "arguments": call_arguments(tool, args),
                    })
                    if result.get("isError"):
                        raise ValueError(f"tools/call returned isError for {tool['name']}")
                    if expect is not None and expect not in json.dumps(result):
                        raise ValueError(f"tools/call reply did not contain {expect!r}")
                    record["passed"] = True
                finally:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            record["error"] = str(error)
        record["seconds"] = round(time.monotonic() - start, 3)
        stderr.seek(0)
        record["network_attempts"] = []
        for raw_line in stderr:
            line = raw_line.decode(errors="replace").rstrip("\r\n")
            if NETWORK_ATTEMPT.search(line):
                record["network_attempts"].append(line[:200])
    return record


class _StubHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            self._send_json(200, {"data": [{"id": "stub"}]})
        elif self.path == "/health":
            self._send_json(200, {"status": "ok"})
        else:
            self._send_json(404, {"error": "not_found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if length > 0:
            self.rfile.read(length)
        if self.path == "/v1/chat/completions":
            self._send_json(200, {
                "id": "stub-1",
                "object": "chat.completion",
                "model": "stub",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": "STUB-OK"},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            })
        else:
            self._send_json(404, {"error": "not_found"})

    def _send_json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def check_ask_local(name, argv, call, args, timeout, cwd, inside):
    """Run ask_local against an in-process OpenAI-compatible stub."""
    if inside:
        try:
            subprocess.run(
                ["ip", "link", "set", "lo", "up"],
                capture_output=True, check=False,
            )
        except OSError:
            pass
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    except OSError as error:
        return {
            "name": name,
            "passed": False,
            "skipped": True,
            "tools": 0,
            "error": f"skipped: could not bind 127.0.0.1 ({error})",
            "seconds": 0.0,
            "network_attempts": [],
        }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        env = {
            "ASK_LOCAL_BACKEND": "openai",
            "ASK_LOCAL_URL": f"http://127.0.0.1:{port}",
            "ASK_LOCAL_MODEL": "stub",
            "ASK_LOCAL_CONFIG": "",
            "ASK_LOCAL_LOG": "",
            "ASK_LOCAL_TIMEOUT": "20",
        }
        return check_server(
            name, argv, call, args, timeout, cwd, env=env, expect="STUB-OK",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def run_in_namespace(argv):
    unshare = shutil.which("unshare")
    if unshare is None:
        print("OFFLINE SMOKE: unshare was not found on PATH", file=sys.stderr)
        return 2
    try:
        result = subprocess.run([
            unshare, "-rn", "--", sys.executable, str(Path(__file__).resolve()),
            "--namespace-child", *argv,
        ], env={**os.environ, "OFFLINE_SMOKE_INSIDE": "1"}, check=False)
    except OSError as error:
        print(f"OFFLINE SMOKE: could not launch unshare -rn ({error})", file=sys.stderr)
        return 2
    if result.returncode in (0, 10):
        return int(result.returncode == 10)
    print(
        f"OFFLINE SMOKE: unshare -rn or its child failed (exit {result.returncode})",
        file=sys.stderr,
    )
    return 2


def print_results(records):
    print(f"{'Server':<12} {'Result':<6} {'Seconds':>7} {'Tools':>5}  Details")
    for record in records:
        if record.get("skipped"):
            status = "skip"
        else:
            status = "pass" if record["passed"] else "fail"
        print(
            f"{record['name']:<12} {status:<6} {record['seconds']:>7.3f} "
            f"{record['tools']:>5}  {record['error'] or ''}"
        )
        for line in record["network_attempts"]:
            print(f"  stderr: {line}")
    failed = [
        record["name"] for record in records
        if not record["passed"] and not record.get("skipped")
    ]
    skipped = sum(1 for record in records if record.get("skipped"))
    if failed:
        print(f"OFFLINE SMOKE: fail — {', '.join(failed)}")
    elif skipped:
        passed = len(records) - skipped
        print(f"OFFLINE SMOKE: pass ({passed}/{len(records)}, {skipped} skipped)")
    else:
        print(f"OFFLINE SMOKE: pass ({len(records)}/{len(records)})")


def main(argv=None, servers=None):
    argv = sys.argv[1:] if argv is None else argv
    servers = SERVERS if servers is None else servers
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-unshare", action="store_true", help="use the current namespace")
    parser.add_argument("--namespace-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=float, default=60, help="seconds per server (default 60)")
    parser.add_argument("--servers", help="comma-separated server names")
    parser.add_argument("--json", action="store_true", help="output records as JSON")
    options = parser.parse_args(argv)
    if not math.isfinite(options.timeout) or options.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    names = list(servers) if options.servers is None else list(dict.fromkeys(
        name.strip() for name in options.servers.split(",")
    ))
    unknown = [name for name in names if name not in servers]
    if unknown:
        parser.error(f"unknown server(s): {', '.join(map(repr, unknown))}")

    inside = os.environ.get("OFFLINE_SMOKE_INSIDE") == "1"
    if not options.no_unshare and not inside:
        return run_in_namespace(argv)

    records = []
    for name in names:
        command, call, args = servers[name]
        if name == "ask_local":
            records.append(check_ask_local(name, command, call, args, options.timeout, ROOT, inside))
        else:
            records.append(check_server(name, command, call, args, options.timeout, ROOT))
    if options.json:
        print(json.dumps(records, indent=2))
    else:
        print_results(records)
    if all(record["passed"] or record.get("skipped") for record in records):
        return 0
    # Distinguish a completed smoke check from unshare's own exit status.
    return 10 if inside and options.namespace_child else 1


if __name__ == "__main__":
    sys.exit(main())
