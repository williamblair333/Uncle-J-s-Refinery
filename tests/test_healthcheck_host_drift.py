"""healthcheck.sh's check_host_drift: a host report naming changed managed config is a WARN (q82).
The function is pulled out of healthcheck.sh and run in bash with stub step/ok/warn/na helpers.
"""
from datetime import datetime, timezone
import json
import re
import subprocess
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_STUBS = 'step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\nna() { echo "NA $*"; }\n'


def _run(tmp_path, report):
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_host_drift\(\) {\n.*?^}\n", hc, re.S | re.M).group(0)
    reports = tmp_path / "state/host-reports"
    reports.mkdir(parents=True)
    (reports / "h1.json").write_text(json.dumps(report))
    script = f'REPO_ROOT="$1"\n{_STUBS}{func}\ncheck_host_drift\n'
    return subprocess.run(["bash", "-c", script, "_", str(tmp_path)], text=True,
                          capture_output=True, check=True).stdout.strip()


def _report(**extra):
    now = datetime.now(timezone.utc).isoformat()
    return {"host": "h1", "time": now, "behind": 0, "dirty": 0, "unpushed": 0, **extra}


def test_changed_config_warns_by_name(tmp_path):
    out = _run(tmp_path, _report(config_drift=["crontab", "~/.claude/CLAUDE.md"]))
    assert out == "WARN h1: config changed: crontab, ~/.claude/CLAUDE.md"


def test_no_config_drift_is_ok(tmp_path):
    assert _run(tmp_path, _report(config_drift=[])).startswith("OK h1:")
    assert _run(tmp_path / "b", _report()).startswith("OK h1:")


def test_remote_checkout_warning_names_reported_host(tmp_path):
    report = _report(host="remote-2", behind=9, dirty=1, unpushed=2)
    assert _run(tmp_path, report) == "WARN remote-2: behind=9, unpushed=2, dirty=1"
