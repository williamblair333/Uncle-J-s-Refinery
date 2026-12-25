"""Leave a one-line status file, so that another account's health check can see a cron job is alive.

    python3 scripts/lib/heartbeat.py telegram-gateway off

Writes $UJ_HEARTBEAT_DIR/<job> (default /srv/agent-outbox/heartbeat): "ok", "off", or what
failed. The file's age is the signal. Without that folder nothing happens, and a failed
write never stops the job.
"""
import os
import sys
from pathlib import Path

DEFAULT_DIR = "/srv/agent-outbox/heartbeat"


def beat(job: str, status: str = "ok") -> bool:
    folder = Path(os.environ.get("UJ_HEARTBEAT_DIR") or DEFAULT_DIR)
    try:
        if not folder.is_dir():
            return False
        temporary = folder / f".{job}.{os.getpid()}"
        temporary.write_text(status + "\n", encoding="utf-8")
        temporary.chmod(0o640)      # cron runs with umask 077; the reader is in the folder's group
        temporary.replace(folder / job)
    except OSError as error:
        print(f"heartbeat {job}: {error}", file=sys.stderr)
        return False
    return True


if __name__ == "__main__":
    beat(*sys.argv[1:3])
