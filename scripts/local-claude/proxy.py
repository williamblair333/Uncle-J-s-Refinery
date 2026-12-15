#!/usr/bin/env python3
"""Anthropic-API shim between Claude Code and a local llama-server (Heretic).

Run Claude Code on the local model (`just local-claude`) and every hook, skill, MCP
server and CLAUDE.md rule comes with it. llama-server speaks the Anthropic Messages
API itself; one thing breaks it:

  Claude Code sends hook context and deferred-tool lists as `role: "system"` entries
  inside `messages`. Qwen's chat template raises "System message must be at the
  beginning" on those, and llama-server answers 500.

fix_request() folds each such entry into the neighbouring user turn, wrapped in
<system-reminder>. It does not touch the top-level system prompt: appending to it
changes the prompt's opening every turn, which kills llama-server's prefix cache
(measured 2026-11-30: 37k tokens re-prefilled per turn, 442 s for 3 turns; folding
into the user turn: 260-883 new tokens per turn, 225 s for 4 turns).

Stdlib only. Logs one line per request (sizes and counts, no content) to
state/local-claude.jsonl.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJ_ROOT = Path(__file__).resolve().parents[2]
LOG = Path(os.environ.get("LOCAL_CLAUDE_LOG", PROJ_ROOT / "state" / "local-claude.jsonl"))
HOP_HEADERS = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding"}


def _blocks(content) -> list:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return list(content or [])


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict))


def _plain_refs(content):
    """ToolSearch answers with tool_reference parts; Qwen4's chat template raises on any
    part type it doesn't know (HTTP 500, 12-15). Say the same thing as text."""
    if not isinstance(content, list):
        return content
    out = []
    for b in content:
        if isinstance(b, dict) and b.get("type") == "tool_reference":
            out.append({"type": "text", "text": f"Tool loaded: {b.get('tool_name') or ''}"})
        elif isinstance(b, dict) and b.get("type") == "tool_result" and "content" in b:
            out.append({**b, "content": _plain_refs(b.get("content"))})
        else:
            out.append(b)
    return out


def fix_request(d: dict) -> tuple[dict, int]:
    """Return (request with no system-role messages, how many were folded)."""
    msgs = d.get("messages")
    if not isinstance(msgs, list) or not all(isinstance(m, dict) for m in msgs):
        return d, 0  # malformed: pass it through and let llama-server answer 400
    plain = [{**m, "content": _plain_refs(m.get("content"))} if "content" in m else m for m in msgs]
    if plain != msgs:
        d, msgs = {**d, "messages": plain}, plain
    kept: list[dict] = []
    moved = 0
    for m in msgs:
        role = m.get("role")
        if role == "system":
            moved += 1
            blk = {"type": "text",
                   "text": f"<system-reminder>\n{_text(m.get('content'))}\n</system-reminder>"}
            if kept and kept[-1]["role"] == "user":
                kept[-1] = {**kept[-1], "content": _blocks(kept[-1]["content"]) + [blk]}
            else:
                kept.append({"role": "user", "content": [blk]})
        elif role == "user" and kept and kept[-1]["role"] == "user":
            # a system entry between two user turns leaves them adjacent: merge
            kept[-1] = {**kept[-1], "content": _blocks(kept[-1]["content"]) + _blocks(m.get("content"))}
        else:
            kept.append(m)
    if not moved:
        return d, 0
    # tool_result blocks must lead their user turn (they answer the tool_use just before)
    for i, m in enumerate(kept):
        c = m.get("content")
        if m["role"] == "user" and isinstance(c, list):
            results = [b for b in c if isinstance(b, dict) and b.get("type") == "tool_result"]
            if results and c[:len(results)] != results:
                kept[i] = {**m, "content": results + [b for b in c if b not in results]}
    return {**d, "messages": kept}, moved


def _log(rec: dict) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass  # logging must never break a request


def make_handler(upstream: str):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _error(self, status: int, message: str) -> int:
            msg = json.dumps({"type": "error", "error": {"type": "api_error", "message": message}}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return status

        def _forward(self, body: bytes | None) -> int:
            req = urllib.request.Request(upstream + self.path, data=body, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in HOP_HEADERS:
                    req.add_header(k, v)
            try:
                resp = urllib.request.urlopen(req, timeout=3600)
            except urllib.error.HTTPError as e:
                resp = e
            except (urllib.error.URLError, OSError) as e:
                return self._error(502, f"local-claude proxy: upstream {upstream} unreachable: {e}")
            status = getattr(resp, "status", None) or resp.code
            self.send_response(status)
            for k, v in resp.headers.items():
                if k.lower() not in HOP_HEADERS:
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:  # stream through: Claude Code reads SSE as it arrives
                chunk = resp.read1(65536)
                if not chunk:
                    break
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            return status

        def do_GET(self):
            if self.path == "/local-claude/health":
                body = json.dumps({"ok": True, "upstream": upstream}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._forward(None)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            rec = {"ts": round(time.time(), 3), "path": self.path.split("?")[0], "bytes_in": len(body)}
            if self.path.startswith("/v1/messages"):
                try:
                    d = json.loads(body)
                except ValueError:
                    d = None
                if isinstance(d, dict):
                    orig = d
                    d, moved = fix_request(d)
                    rec.update(moved_system=moved, n_messages=len(d.get("messages") or []),
                               n_tools=len(d.get("tools") or []))
                    if d is not orig:  # folded system turns or rewrote tool_reference parts
                        body = json.dumps(d).encode()
            t0 = time.monotonic()
            try:
                rec["status"] = self._forward(body)
            except (BrokenPipeError, ConnectionResetError):
                rec["status"] = "client_gone"  # Claude Code hung up (Esc / ctrl-c)
            rec["secs"] = round(time.monotonic() - t0, 2)
            _log(rec)

        def log_message(self, *args):
            pass

    return Handler


def parse_result(text: str) -> tuple[bool, str]:
    """(ok, summary) from `claude -p --output-format json` output, which hooks may precede."""
    d: dict = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("type") == "result":
            d = o
    if not d:
        return False, "no result object in claude output"
    summary = f"{d.get('result', '')!s} ({int(d.get('duration_ms') or 0) // 1000} s, {d.get('num_turns')} turns)"
    return not d.get("is_error"), summary


def main() -> None:
    if sys.argv[1:2] == ["--parse-result"]:  # used by `just local-claude check`
        ok, summary = parse_result(sys.stdin.read())
        print(summary)
        sys.exit(0 if ok else 1)
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=int(os.environ.get("LOCAL_CLAUDE_PORT", "8094")))
    ap.add_argument("--upstream", default=os.environ.get("LOCAL_CLAUDE_UPSTREAM", "http://127.0.0.1:8090"))
    a = ap.parse_args()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.upstream.rstrip("/")))
    print(f"local-claude proxy: 127.0.0.1:{a.port} -> {a.upstream}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
