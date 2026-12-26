#!/usr/bin/env python3
"""Say whether Langfuse still receives traces, by comparing its newest one with the newest Claude session. Read-only.

A trace is sent after each reply. In May 2026 that had stopped, and the only check for it accepted a trace of
any age and ran only with --full, which nothing scheduled used. Comparing with the newest session instead of the
clock keeps a PC that was off for a week from looking broken; a day of slack covers a long first turn.

Prints one line: OK, NA (not set up, not answering or nothing to compare) or WARN, then why. Machines that share
one Langfuse share its newest trace, so one of them stopping isn't seen here.
"""
import base64
import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SLACK = timedelta(days=1)


def newest_trace(host, public, secret):
    """The newest trace's time, or None when there is none."""
    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    request = urllib.request.Request(f"{host.rstrip('/')}/api/public/traces?limit=1",
                                     headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(request, timeout=3) as reply:
        rows = json.load(reply)["data"]
    return datetime.fromisoformat(rows[0]["timestamp"].replace("Z", "+00:00")) if rows else None


def newest_session(home):
    times = []
    for path in (home / ".claude/projects").glob("*/*.jsonl"):
        try:
            times.append(path.stat().st_mtime)
        except OSError:  # removed while we looked
            continue
    return datetime.fromtimestamp(max(times), timezone.utc) if times else None


def check(home):
    try:
        env = json.loads((home / ".claude/settings.json").read_text(encoding="utf-8")).get("env", {})
    except FileNotFoundError:
        env = {}
    keys = [env.get(f"LANGFUSE_{k}") for k in ("HOST", "PUBLIC_KEY", "SECRET_KEY")]
    if not any(keys):
        return "NA Langfuse not configured"
    if not all(keys):
        return "WARN Langfuse is only partly configured: host, public key and secret key are all needed"
    session = newest_session(home)
    if session is None:
        return "NA no Claude session here yet"
    try:
        trace = newest_trace(*keys)
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            return f"WARN Langfuse refuses the configured keys (HTTP {err.code}), so no trace arrives"
        return f"WARN Langfuse answered HTTP {err.code} when asked for its newest trace"
    except OSError:
        return "NA Langfuse didn't answer; its API step says more"
    except (ValueError, KeyError, TypeError, AttributeError):
        return "WARN Langfuse's list of traces has a form this check can't read"
    if trace is None:
        return "WARN Langfuse holds no trace at all"
    if session - trace > SLACK:
        return f"WARN the newest trace is from {trace:%Y-%m-%d %H:%M} UTC, the newest session from {session:%Y-%m-%d %H:%M} UTC"
    return f"OK newest trace {trace:%Y-%m-%d %H:%M} UTC"


if __name__ == "__main__":
    print(check(Path.home()))
