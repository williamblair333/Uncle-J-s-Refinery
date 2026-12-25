"""install.sh must not lose a working MCP registration when the new one can't be added (audit 2026-12-24, problem 3)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"

# Stand-in for the claude CLI: registrations live in a JSON file, scope -> name -> command.
# FAIL_ADD=all refuses every add; FAIL_ADD=<name> refuses only that name.
FAKE = r'''#!/usr/bin/env python3
import json, os, sys
db = os.environ["FAKE_DB"]
reg = json.load(open(db))
_, _mcp, verb, _s, scope, name, *cmd = sys.argv
if verb == "remove":
    if name not in reg[scope]:
        sys.exit(1)
    del reg[scope][name]
elif verb == "add":
    if os.environ.get("FAIL_ADD") in ("all", name):
        sys.exit("error: add refused")
    if name in reg[scope]:
        sys.exit("error: already exists")
    reg[scope][name] = [c for c in cmd if c != "--"]
json.dump(reg, open(db, "w"))
'''


def functions() -> str:
    """step, warn and mcp_add as install.sh has them."""
    lines = INSTALL.read_text().splitlines()
    out = []
    for start in ("step()", "warn() {", "mcp_add() {"):
        i = next(n for n, line in enumerate(lines) if line.startswith(start))
        j = i if start == "step()" else next(n for n in range(i, len(lines)) if lines[n] == "}")
        out += lines[i:j + 1]
    return "\n".join(out)


@pytest.fixture
def add(tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    db, log = tmp_path / "db.json", tmp_path / "log"

    def go(before, fail=""):
        db.write_text(json.dumps({"local": {}, "project": {}, "user": {}, **before}))
        log.write_text("")
        script = f'set -euo pipefail\nlog={log}\nstep Registering\n{functions()}\n'.replace(
            "step Registering\n", "", 1) + "step Registering\nmcp_add demo -- new-server '/a b' --flag\necho reached-the-end\n"
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
                                "FAKE_DB": str(db), "FAIL_ADD": fail})
        return p, json.loads(db.read_text()), log.read_text()

    return go


def test_new_registration_replaces_the_old_in_every_scope(add):
    old = {"demo": ["old-server"]}
    p, reg, log = add({"local": dict(old), "project": dict(old), "user": dict(old)})
    assert p.returncode == 0, p.stderr
    assert reg == {"local": {}, "project": {}, "user": {"demo": ["new-server", "/a b", "--flag"]}}
    assert log == ""


def test_first_registration(add):
    p, reg, _ = add({})
    assert p.returncode == 0, p.stderr
    assert reg["user"] == {"demo": ["new-server", "/a b", "--flag"]}


def test_refused_add_keeps_the_old_registration_and_warns(add):
    before = {"local": {"demo": ["old-local"]}, "user": {"demo": ["old-server"]}}
    p, reg, log = add(before, fail="all")
    assert reg["user"] == {"demo": ["old-server"]}
    assert reg["local"] == {"demo": ["old-local"]}
    assert "demo" in log and "claude mcp add -s user demo -- new-server /a\\ b --flag" in log
    assert "reached-the-end" in p.stdout  # the other servers still get their turn


def test_add_that_fails_after_the_trial_says_it_is_missing(add):
    p, reg, log = add({"user": {"demo": ["old-server"]}}, fail="demo")
    assert reg["user"] == {}
    assert "missing" in log
    assert "reached-the-end" in p.stdout


def test_leftover_trial_entry_does_not_block(add):
    p, reg, _ = add({"user": {"demo-install-trial": ["x"], "demo": ["old-server"]}})
    assert p.returncode == 0, p.stderr
    assert reg["user"] == {"demo": ["new-server", "/a b", "--flag"]}
