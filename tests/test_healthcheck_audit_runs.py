"""healthcheck.sh must say when a nightly audit stops running: an audit that is silent looks like a good one."""
import gzip
from pathlib import Path
import re
import shlex
import subprocess
import time

import pytest

REPO = Path(__file__).resolve().parents[1]
CRON = "30 5 * * * bash /x/scripts/qf-drift-audit.sh >> /x/log 2>&1 # qf-drift-audit\n"
NOW = time.strftime("%Y-%m-%d %H:%M:%S")


def check(tmp_path: Path, cron: str = CRON, age_days: float | None = 0, uptime: int = 90000, off: str = "",
          after: str = "", rotated: bool = False, log_text: str | None = None) -> str:
    """age_days: the last finished run in the log; after: what cron wrote below it. The file itself is always fresh."""
    text = (REPO / "healthcheck.sh").read_text()
    body = text[text.index("check_audit_runs() {"):]
    body = body[:body.index("\n}\n") + 3]
    (tmp_path / "state").mkdir()
    (tmp_path / "cron").write_text(cron)
    log = tmp_path / "state/qf-drift-audit.log"
    if age_days is not None:
        then = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - age_days * 86400 - 60))
        run = f"{then}-05:00 OK findings=0\n"
        if rotated:
            with gzip.open(f"{log}.20270102.gz", "wt") as archive:
                archive.write(run)
            run = ""
        log.write_text(run + after)
    if log_text is not None:
        log.write_text(log_text)
    script = ('step() { :; }; hint() { :; }; record_fail() { echo "record $*"; }\n'
              'warn() { echo "warn $*"; }; ok() { echo "ok $*"; }; bad() { echo "bad $*"; }\n'
              f'crontab() {{ cat {shlex.quote(str(tmp_path / "cron"))}; }}\n'
              f'feature_disabled() {{ [ "$1" = {shlex.quote(off or "-")} ]; }}\n'
              f"REPO_ROOT={shlex.quote(str(tmp_path))} HEALTHCHECK_UPTIME_S={uptime}\n{body}check_audit_runs\n")
    res = subprocess.run(["bash", "-uc", script], capture_output=True, text=True, timeout=30)
    assert res.stderr == ""
    return res.stdout


@pytest.mark.parametrize(("given", "said"), [
    ({}, "ok 1 audit job(s)"),
    ({"age_days": 3}, "ok 1 audit job(s)"),                         # nights with the PC off
    ({"age_days": 4}, "bad qf-drift-audit last finished 4 days ago"),
    ({"age_days": 4, "uptime": 600}, "warn qf-drift-audit last finished 4 days ago"),
    ({"age_days": None}, "warn qf-drift-audit has a cron line and no finished run yet"),
    ({"cron": ""}, "warn qf-drift-audit ran on this host before, but has no cron line now"),
    ({"cron": "#" + CRON}, "warn qf-drift-audit ran on this host before, but has no cron line now"),
    ({"cron": "", "age_days": None}, "ok 0 audit job(s)"),          # a host without audits
    ({"age_days": 99, "off": "qf-drift-audit"}, "ok 0 audit job(s)"),
    # It dies at its start each night, and cron writes the error to the same log.
    ({"age_days": 12, "after": "bash: /x/scripts/qf-drift-audit.sh: No such file or directory\n"},
     "bad qf-drift-audit last finished 12 days ago"),
    ({"log_text": "python3: can't open file\n"}, "warn qf-drift-audit has a cron line, but its log names no finished run"),
    ({"log_text": "2027-99-99 05:30:00 OK\n"}, "warn qf-drift-audit has a cron line, but its log names no finished run"),
    # A lock that is never let go: a dated line each night, and no run.
    ({"age_days": 12, "after": f"{NOW} another run holds the lock; exiting\n"},
     "bad qf-drift-audit last finished 12 days ago"),
    ({"age_days": 12, "after": f"{NOW} another public mirror push is running; skipped\n"},
     "bad qf-drift-audit last finished 12 days ago"),
    ({"after": "bill/spore#80 merged 2026-12-21T16:26:01Z by bill: acknowledged raw_merge\n"}, "ok 1 audit job(s)"),
    ({"age_days": 1, "rotated": True}, "ok 1 audit job(s)"),        # the log is empty until the next run
    ({"age_days": 12, "rotated": True}, "bad qf-drift-audit last finished 12 days ago"),
])
def test_what_is_said(tmp_path: Path, given: dict, said: str) -> None:
    out = check(tmp_path, **given)
    assert out.startswith(said), out
    assert ("record audit-stopped-qf-drift-audit" in out) is said.startswith("bad")


def test_the_tags_and_switches_are_the_scripts_own() -> None:
    """A renamed tag or switch would make the check skip that audit without a word."""
    text = (REPO / "healthcheck.sh").read_text()
    rows = [line.split() for line in text.split("<<'AUDITS'\n")[1].split("\nAUDITS\n")[0].splitlines()]
    scripts = {"qf-drift-audit": "qf-drift-audit.sh", "qf-break-glass-audit": "qf-break-glass-audit.sh",
               "qf-rate-limits": "qf_rate_limits.py", "qf-public-mirror-push": "public_mirror_push.sh",
               "qf-weekly-digest": "qf_weekly_digest.py"}
    assert [row[0] for row in rows] == list(scripts)
    for tag, switch, file, _ in rows:
        source = (REPO / "scripts" / scripts[tag]).read_text()
        assert re.search(rf"""(TAG=|is_off\(["']){switch}\b""", source), (tag, switch)
        assert tag in source and Path(file).name in source, (tag, file)
