"""healthcheck.sh's check_host_drift: a host report naming changed managed config is a WARN (q82).
The function is pulled out of healthcheck.sh and run in bash with stub step/ok/warn/na helpers.
"""
from datetime import datetime, timezone
import json
import re
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_STUBS = 'step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\nna() { echo "NA $*"; }\n'


def _run(tmp_path, report, collect=None):
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_host_drift\(\) {\n.*?^}\n", hc, re.S | re.M).group(0)
    reports = tmp_path / "state/host-reports"
    reports.mkdir(parents=True)
    (reports / "h1.json").write_text(json.dumps(report))
    if collect is not None:
        (tmp_path / "state/host-collect.json").write_text(collect)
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


def test_listed_host_that_never_reported_warns(tmp_path, monkeypatch):
    # The collector writes the file, the health check reads it: one path, one format.
    import sys
    monkeypatch.syspath_prepend(str(_REPO / "scripts"))
    sys.modules.pop("host_report", None)
    import host_report
    root = tmp_path / "collector"
    (root / "config").mkdir(parents=True)
    (root / "config/hosts.txt").write_text("h1\nghost\n")

    def read_remote(name):
        if name == "ghost":
            raise ValueError("SSH connection failed (exit 255)")
        return json.dumps(_report(head="abc1234", branch="main")).encode()

    monkeypatch.setattr(host_report, "read_remote", read_remote)
    host_report.collect_hosts(root, "local")
    out = _run(tmp_path / "health", _report(), (root / "state/host-collect.json").read_text()).splitlines()
    assert out[0].startswith("OK h1:")
    today = datetime.now(timezone.utc).date().isoformat()
    assert out[1:] == [f"WARN ghost: listed in config/hosts.txt, no answer since tracking began on {today} "
                       "(SSH connection failed (exit 255)); fix SSH to it or remove the name"]


def test_unreadable_collect_status_warns(tmp_path):
    assert "WARN state/host-collect.json: unreadable" in _run(tmp_path, _report(), "{broken")


@pytest.mark.parametrize("hosts", ["h1\nnick\n", "nick\nh1\n"])
def test_two_listed_names_for_one_machine_warn_about_the_wrong_one(tmp_path, monkeypatch, hosts):
    # tc-vmh-03's SSH address led to tc-vmh-02, and both counted as reached (2026-12-26).
    import sys
    monkeypatch.syspath_prepend(str(_REPO / "scripts"))
    sys.modules.pop("host_report", None)
    import host_report
    root = tmp_path / "collector"
    (root / "config").mkdir(parents=True)
    (root / "config/hosts.txt").write_text(hosts)
    monkeypatch.setattr(host_report, "read_remote",
                        lambda name: json.dumps(_report(head="abc1234", branch="main")).encode())
    host_report.collect_hosts(root, "local")
    out = _run(tmp_path / "health", _report(), (root / "state/host-collect.json").read_text()).splitlines()
    assert out[0].startswith("OK h1:")
    assert out[1:] == ["WARN nick: SSH to this name reaches h1, which config/hosts.txt lists too, so nick itself "
                       "is not checked; fix its SSH address or remove the name"]


def test_a_wrong_address_stays_known_while_the_machine_is_off(tmp_path, monkeypatch):
    # 2027-01-01: tc-vmh-02 was off for one night, and the warning about tc-vmh-03's address was gone.
    import sys
    monkeypatch.syspath_prepend(str(_REPO / "scripts"))
    sys.modules.pop("host_report", None)
    import host_report
    (tmp_path / "config").mkdir()
    (tmp_path / "config/hosts.txt").write_text("h1\nnick\n")
    answers = {}

    def read_remote(name):
        if name not in answers:
            raise ValueError("SSH connection failed (exit 255)")
        return json.dumps({**_report(head="abc1234", branch="main"), "host": answers[name]}).encode()

    def collect(**now):
        answers.clear()
        answers.update(now)
        host_report.collect_hosts(tmp_path, "local")
        return {n: e.get("same_as") for n, e in json.loads((tmp_path / "state/host-collect.json").read_text()).items()}

    monkeypatch.setattr(host_report, "read_remote", read_remote)
    assert collect(h1="h1", nick="h1") == {"h1": None, "nick": "h1"}
    assert collect() == {"h1": None, "nick": "h1"}
    assert collect(nick="h1") == {"h1": None, "nick": "h1"}
    assert collect(h1="h1", nick="nick") == {"h1": None, "nick": None}
    assert collect() == {"h1": None, "nick": None}
