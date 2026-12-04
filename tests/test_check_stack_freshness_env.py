"""check-stack-freshness.sh: a big GitHub compare response must not break every later command.

2026-12-04: run from a fresh worktree, the script printed `curl: Argument list too long` and `awk: Argument list
too long` and exited 126. show_commits_since exported the whole compare JSON (jcodemunch-mcp was 234 commits
behind) as an environment variable; one env string over Linux's 128 KiB limit makes every later exec fail E2BIG.

The test runs a copy of the script against a stub `curl` that serves a compare JSON well over 128 KiB, with npm,
uvx, docker and git stubbed so nothing touches the network or the host.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check-stack-freshness.sh"
LOCKED = "a" * 40
HEAD = "b" * 40

CURL = r"""#!/usr/bin/env bash
url="${@: -1}"
case "$url" in
  */compare/*) cat "$STUB_COMPARE" ;;
  */commits/HEAD) printf '{"sha":"%s","commit":{"committer":{"date":"2026-12-04T00:00:00Z"}}}' "$STUB_HEAD" ;;
  *) echo '{}' ;;
esac
"""


def _compare_json(path):
    commits = [{"sha": f"{i:040x}", "commit": {"committer": {"date": "2026-12-0%dT00:00:00Z" % (1 + i % 3)},
                                                "message": f"commit number {i}\n\nbody"}} for i in range(20)]
    # Pad to ~300 KiB, like a real compare response with file patches.
    data = {"ahead_by": 20, "commits": commits, "files": [{"patch": "x" * 1000} for _ in range(300)]}
    path.write_text(json.dumps(data))
    assert path.stat().st_size > 256 * 1024


def _run(tmp_path):
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts" / SCRIPT.name)
    (root / "uv.lock").write_text(
        '[[package]]\nname = "jcodemunch-mcp"\nversion = "1.0"\n'
        f'source = {{ git = "https://github.com/jgravelle/jcodemunch-mcp.git#{LOCKED}" }}\n')
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "curl").write_text(CURL)
    for tool in ("npm", "uvx", "docker", "git"):   # nothing else may reach out during the test
        (stub / tool).write_text("#!/bin/sh\nexit 1\n")
    for f in stub.iterdir():
        f.chmod(0o755)
    compare = tmp_path / "compare.json"
    _compare_json(compare)
    env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "STUB_COMPARE": str(compare),
           "STUB_HEAD": HEAD, "GITHUB_TOKEN": ""}
    return subprocess.run(["bash", str(root / "scripts" / SCRIPT.name)], env=env,
                          capture_output=True, text=True, timeout=120)


def test_big_compare_response_does_not_break_later_commands(tmp_path):
    r = _run(tmp_path)
    assert "Argument list too long" not in r.stderr, r.stderr[-1500:]
    assert r.returncode == 1, (r.returncode, r.stderr[-800:])   # 1 = an upgrade is available, not 126
    assert f"{LOCKED[:7]} → {HEAD[:7]}" in r.stdout
    assert "commit number 19" in r.stdout                      # the commits were read from the big response
    assert "... 5 more commits" in r.stdout                    # the line the DIM/NC NameError used to hide
