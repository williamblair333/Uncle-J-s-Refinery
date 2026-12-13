"""Shared configuration and file handling for context percentage hooks."""

import json
import math
import os
import re
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parents[1]


def load_object(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def load_config():
    return load_object((ROOT / "config/context-pct.json").read_text(encoding="utf-8"))


def sample_path(config, event):
    session_id = event["session_id"]
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise ValueError("invalid session ID")
    return ROOT / config["state_dir"] / f"{session_id}.json"


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("expected a finite nonnegative number")
    return value


def percentage(value):
    value = number(value)
    if value > 100:
        raise ValueError("context usage exceeds 100 percent")
    return value


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            json.dump(data, tmp, indent=2)
            tmp.write("\n")
            tmp.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
