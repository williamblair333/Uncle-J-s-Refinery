"""Publish the latest Claude Code context reading and render the status line."""

import subprocess
import sys
import time

from common import atomic_write, load_config, load_object, number, percentage, sample_path


def record(event):
    context = event["context_window"]
    sample = {
        "pct": percentage(context["used_percentage"]),
        "window": number(context["context_window_size"]),
        "input_tokens": number(context["total_input_tokens"]),
        "ts": time.time(),
    }
    if not sample["window"]:
        raise ValueError("invalid context window size")
    atomic_write(sample_path(load_config(), event), sample)
    return f"ctx {int(sample['pct'])}%"


def chained_output(command, raw):
    try:
        result = subprocess.run(
            command, shell=True, input=raw, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=2, check=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return result.stdout.decode("utf-8", errors="replace").rstrip("\r\n")


def main():
    raw = sys.stdin.buffer.read()
    event = load_object(raw)
    try:
        context = record(event)
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        context = ""
    previous = chained_output(sys.argv[1], raw) if len(sys.argv) > 1 else ""
    if previous or context:
        print(" | ".join(part for part in (previous, context) if part), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RecursionError):
        pass
