"""Tell Claude the last known usage and when to start the session handoff."""

import json
import sys
import time

from common import load_config, load_object, number, percentage, sample_path


def usage_note(usage, config):
    """The subscription usage line, plus the pause-and-wake instruction past a threshold. "" on any bad input."""
    try:
        return _usage_note(usage, config)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return ""


def _usage_note(usage, config):
    if not isinstance(usage, dict):
        return ""
    limits = config.get("usage_pause_pct", {})
    parts, over = [], []
    for name, label in (("five_hour", "5h"), ("seven_day", "7d")):
        window = usage.get(name)
        if not isinstance(window, dict):
            continue
        pct, reset = percentage(window["pct"]), number(window["resets_at"])
        parts.append(f"{label} {int(pct)}% (resets {time.strftime('%Y-%m-%d %H:%M', time.localtime(reset))})")
        if name in limits and pct >= percentage(limits[name]):
            over.append((reset, label))
    if not parts:
        return ""
    note = "\nClaude usage: " + ", ".join(parts) + "."
    if over:
        reset, label = max(over)
        wake = time.localtime(reset + number(config.get("wake_delay_seconds", 120)))
        cron = f"{wake.tm_min} {wake.tm_hour} {wake.tm_mday} {wake.tm_mon} *"
        note += (
            f"\nClaude {label} usage is near its limit: hand bounded work to agy if delegate_status shows quota, "
            "finish the current step, write your handoff FRESH START, tell the partner session you are pausing, "
            f'then CronCreate a one-shot (recurring false) with cron "{cron}" '
            f"({time.strftime('%H:%M on %b %d', wake)}) and the prompt \"Usage is back: read your handoff FRESH START, "
            'resume, and wake the partner session.", and start no new work until it fires.'
        )
    return note


def main():
    event = load_object(sys.stdin.buffer.read())
    config = load_config()
    sample = load_object(sample_path(config, event).read_text(encoding="utf-8"))
    age = time.time() - number(sample["ts"])
    if not 0 <= age < number(config["max_age_seconds"]):
        return

    pct = percentage(sample["pct"])
    display_pct = f"{int(pct)}%"
    context = f"context {display_pct}\nStart your reply with `context {display_pct}`."
    if pct >= percentage(config["threshold_pct"]):
        context += (
            f"\nContext is at {display_pct}: finish the current step, run the session-end-checklist skill, "
            f"write the next-session handoff into {config['handoff_path']}, and give William the restart line."
        )
    context += usage_note(sample.get("usage"), config)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": context,
    }}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
