"""Per-host kill switch for QF cron jobs via state/disabled-features.

Reads the same per-host file as healthcheck.sh's feature_disabled(). Any
OSError or UnicodeError returns False so a missing or unreadable file fails
open (feature stays ON).
"""

from pathlib import Path


def is_off(tag: str, root: Path) -> bool:
    """Return True only when root/state/disabled-features has a stripped line equal to tag."""
    try:
        text = (root / "state/disabled-features").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    return any(line.strip() == tag for line in text.splitlines())
