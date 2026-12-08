"""Tell Claude the last known usage and when to start the session handoff."""

import json
import sys
import time

from common import load_config, load_object, number, percentage, sample_path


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
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": context,
    }}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
