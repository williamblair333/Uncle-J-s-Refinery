"""File operations shared by the Codex installers."""

import argparse
import os
import stat
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read_optional(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def write_atomic(path, data, mode=0o600):
    if read_optional(path) == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def update(path, previous, data, *, backup=True):
    if previous == data:
        return
    mode = stat.S_IMODE(path.stat().st_mode) if previous is not None else 0o600
    if backup and previous is not None:
        write_atomic(path.with_name(path.name + ".bak"), previous)
    write_atomic(path, data, mode)


def installer_args(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--uninstall", action="store_true")
    return parser


def codex_home():
    value = os.environ.get("CODEX_HOME")
    if not value:
        raise ValueError("Set CODEX_HOME to the intended Codex configuration directory")
    return Path(value).expanduser().resolve()
