"""Exercise the nightly drift audit against local Gitea, runner, and alert stubs."""

from base64 import b64encode
from io import BytesIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[1]
REFINERY = "Uncle-J-s-Refinery"
TOKEN = "private-gitea-token-9f3"
PATTERNS = ".gitea/workflows/**;.github/workflows/**;.quality/**"
RISK_HEADER = ("| ID | Risk | Why accepted | Accepted by | Accepted | Review by | Source |\n"
               "| --- | --- | --- | --- | --- | --- | --- |\n")


def risk_table(*rows):
    return "# Risk register\n\n" + RISK_HEADER + "".join(
        f"| {rid} | private risk text | why | manager | {accepted} | {review} | LOG |\n"
        for rid, accepted, review in rows)


@pytest.fixture(autouse=True)
def risk_register_env(tmp_path_factory, monkeypatch):
    # The real register is in gitignored review/, absent on a clean machine (CI): in-process audit
    # tests get a valid one. The subprocess `audit` fixture builds its own env and register.
    path = tmp_path_factory.mktemp("risk") / "RISK-REGISTER.md"
    path.write_text(risk_table(("R1", "2026-01-01", "2099-01-01")))
    monkeypatch.setenv("QF_DRIFT_RISK_REGISTER", str(path))
    return path


def test_unset_register_on_a_clean_checkout_is_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("QF_DRIFT_RISK_REGISTER")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts/qf_drift_audit.py", scripts)
    check = runpy.run_path(str(scripts / "qf_drift_audit.py"))["check_risk_register"]
    assert check() == ["risk register missing"]


@pytest.fixture
def audit(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("qf_drift_audit.py", "qf-drift-audit.sh"):
        shutil.copy(ROOT / "scripts" / name, scripts)

    config = tmp_path / "config"
    config.mkdir()
    shutil.copy(ROOT / "config/qf-onboard.toml", config)
    (config / "qf-drift-vendored.txt").touch()
    (config / "qf-drift-mirrors.txt").touch()
    requests = []
    rules = {
        repo: [dict(
            rule_name="main", enable_status_check=True, status_check_contexts=["ci", "lint"],
            merge_whitelist_usernames=["alice", "bob"], block_admin_merge_override=True,
            protected_file_patterns=PATTERNS + (";docs/quality-framework/**" if repo == REFINERY else ""),
            created_at="old", updated_at="old",
        )]
        for repo in (REFINERY, "spore")
    }
    failures = {}

    runners = tmp_path / "runner rows.txt"
    runners.write_text("1|existing|42|0|private-label\n")
    command = tmp_path / "runners.sh"
    command.write_text('test -z "${GITEA_TOKEN+x}" || exit 98\ncat "$1"\n')
    alerts = tmp_path / "alerts"
    alert = tmp_path / "alert.sh"
    alert.write_text(
        '[ "$#" -eq 1 ] && [ -z "${GITEA_TOKEN+x}" ] || exit 99\n'
        'printf "%s\\0" "$1" >> "$ALERT_LOG"\n'
    )
    state = tmp_path / "audit-state"
    (tmp_path / "review/quality-framework").mkdir(parents=True)
    (tmp_path / "review/quality-framework/RISK-REGISTER.md").write_text(risk_table(("R1", "2026-01-01", "2099-01-01")))
    env = dict(
        PATH=os.environ["PATH"], HOME=str(tmp_path), GITEA_TOKEN=TOKEN,
        QF_DRIFT_STATE=str(state), QF_DRIFT_RUNNERS_CMD=shlex.join(["bash", str(command), str(runners)]),
        QF_DRIFT_ALERT=f"bash {alert}", ALERT_LOG=str(alerts),
    )
    log = tmp_path / "state" / "qf-drift-audit.log"
    baseline = state / "drift-baseline"
    alerted = state / "alerted-findings.txt"

    def run(*args, wrapper=False):
        argv = ["bash", str(scripts / "qf-drift-audit.sh")] if wrapper else [
            sys.executable, "-E", "-s", str(scripts / "qf_drift_audit.py"),
        ]
        result = subprocess.run(
            [*argv, *args], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10,
        )
        assert TOKEN not in result.stdout + result.stderr
        for path in [log, alerts, alerted, *baseline.rglob("*.json"), baseline / "runners.txt"]:
            if path.is_file():
                assert TOKEN not in path.read_text()
        return result

    def seed():
        result = run("--update-baseline")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "saved runners.txt" in result.stdout

    return SimpleNamespace(
        run=run, seed=seed, rules=rules, requests=requests, failures=failures,
        runners=runners, command=command, baseline=baseline, alerts=alerts, log=log,
        env=env, root=tmp_path, alerted=alerted,
    )


@pytest.fixture
def gitea(audit):
    api = {}

    class Gitea(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_request(self):
            audit.requests.append((self.command, self.path, self.headers.get("Authorization")))
            if self.path.startswith("/api/v1/user/repos?"):
                api[self.path] = []
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"[]")
                return
            repo = self.path.split("/")[5]
            base = f"/api/v1/repos/bill/{repo}"
            api[base] = {"default_branch": "main"}
            api.setdefault(base + "/git/trees/main?recursive=1&per_page=10000", {"tree": []})
            api[base + "/branch_protections"] = audit.rules[repo]
            self.send_response(audit.failures.get(repo, 200))
            self.end_headers()
            self.wfile.write(json.dumps(api[self.path]).encode())

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_request

    with ThreadingHTTPServer(("127.0.0.1", 0), Gitea) as server:
        audit.env["QF_DRIFT_GITEA"] = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
    for method, path, authorization in audit.requests:
        assert method == "GET"
        assert path in api
        assert authorization == f"token {TOKEN}"


MOUNT = b"jobs:\n  ci:\n    container:\n      volumes:\n        - act-toolcache:/opt/cache\n"


@pytest.fixture
def toolcache(monkeypatch):
    from scripts import qf_drift_audit as drift

    monkeypatch.setenv("QF_DRIFT_OWNER", "bill")
    tree = {"tree": []}
    blobs = {}
    requests = []

    def add(path, content):
        sha = str(len(blobs))
        tree["tree"].append({"type": "blob", "path": path, "sha": sha})
        blobs[f"git/blobs/{sha}"] = {"content": b64encode(content).decode()}
        return blobs[f"git/blobs/{sha}"]

    def gitea_json(repo, path, token, section):
        requests.append((repo, path))
        if repo == "bill/x":
            raise drift.AuditError("x unreadable")
        assert repo == "bill/spore" and token == TOKEN
        if path == "":
            return {"default_branch": "trunk"}
        if path.startswith("git/trees/"):
            return tree
        return blobs[path]

    monkeypatch.setattr(drift, "gitea_json", gitea_json)
    return SimpleNamespace(check=lambda repos, token: drift.check_toolcache(repos, token),
                           add=add, tree=tree, requests=requests)


def test_toolcache_default_branch(toolcache):
    assert toolcache.check(["spore"], TOKEN) == []
    assert toolcache.requests == [
        ("bill/spore", ""), ("bill/spore", "git/trees/trunk?recursive=1&per_page=10000"),
    ]


@pytest.mark.parametrize("directory", [".gitea", ".github"])
def test_toolcache_workflows(toolcache, directory):
    path = f"{directory}/workflows/build.yml"
    toolcache.add(path, MOUNT)
    toolcache.add("README.md", b"act-toolcache")
    toolcache.add(f"{directory}/workflows/test.yml", b"jobs: {}")
    assert toolcache.check(["spore"], TOKEN) == [
        f"toolcache: spore:{path} names act-toolcache (shared job cache; QF f11)"
    ]


def test_toolcache_truncated_tree(toolcache):
    toolcache.tree["truncated"] = True
    assert toolcache.check(["spore"], TOKEN) == [
        "toolcache: spore tree truncated; workflows not fully checked"
    ]


def test_toolcache_pages_a_large_tree(toolcache, monkeypatch):
    """Gitea pages a big recursive tree (the Refinery's is truncated on page 1); page 2 is read too."""
    from scripts import qf_drift_audit as drift
    first = toolcache.add(".gitea/workflows/a.yml", b"jobs: {}\n")
    second = toolcache.add(".gitea/workflows/b.yml", b"volumes: [act-toolcache:/x]\n")
    entries = list(toolcache.tree["tree"])
    original = drift.gitea_json

    def paged(repo, path, token, section):
        if path.startswith("git/trees/"):
            toolcache.requests.append((repo, path))
            return ({"tree": entries[1:], "truncated": False} if path.endswith("&page=2")
                    else {"tree": entries[:1], "truncated": True})
        return original(repo, path, token, section)

    monkeypatch.setattr(drift, "gitea_json", paged)
    assert drift.check_toolcache(["spore"], TOKEN) == [
        "toolcache: spore:.gitea/workflows/b.yml names act-toolcache (shared job cache; QF f11)"
    ]
    assert ("bill/spore", "git/trees/trunk?recursive=1&per_page=10000&page=2") in toolcache.requests
    assert first and second


def test_toolcache_continues_after_error(toolcache):
    toolcache.add(".gitea/workflows/ci.yml", MOUNT)
    assert toolcache.check(["x", "spore"], TOKEN) == [
        "x unreadable",
        "toolcache: spore:.gitea/workflows/ci.yml names act-toolcache (shared job cache; QF f11)",
    ]


def test_toolcache_bad_base64(toolcache):
    blob = toolcache.add(".gitea/workflows/ci.yml", b"")
    blob["content"] = "!!!!"
    assert toolcache.check(["spore"], TOKEN) == ["toolcache: spore workflows unreadable"]


def _steps(*steps, top=""):
    return (top + "jobs:\n  unit:\n    steps:\n" + "".join(steps)).encode()


@pytest.mark.parametrize("run", [
    "pytest -q | tee log.txt",
    "set -eu\n          python3 -m pytest tests 2>&1 | tail -5",
    "FOO=1 uv run pytest \\\n            -q | tee log.txt",
    "just test | tee log.txt",
    "npm run test |& tee log.txt",
    "cd app && cargo test | tee log.txt",
    ".venv/bin/pytest -q | tee log.txt",
    "# TODO: add pipefail\n          pytest -q | tee log.txt",
    "make -j4 test | tee log.txt",
    "npm --prefix web test | tee log.txt",
    "just test-unit | tee log.txt",
    "pytest tests/install -k add | tee log.txt",
    "timeout 60 uv run --with x pytest | tee log.txt",
    "OUT=$(pytest -q | tail -1 >log.txt)",
    "(cd app && pytest) | tee log.txt",
])
def test_piped_test_without_pipefail_is_a_finding(toolcache, run):
    toolcache.add(".gitea/workflows/ci.yml", _steps(f"      - run: |\n          {run}\n"))
    findings = toolcache.check(["spore"], TOKEN)
    assert len(findings) == 1 and findings[0].startswith("piped-test: spore:.gitea/workflows/ci.yml job unit pipes ")
    assert "log.txt" not in findings[0]     # the command's name only: a line can hold a secret


@pytest.mark.parametrize("step", [
    "      - run: pytest -q\n",
    "      - run: pytest -q || true\n",
    "      - run: |\n          set -o pipefail\n          pytest -q | tee log.txt\n",
    "      - run: pytest -q | tee log.txt\n        shell: bash\n",
    "      - run: pip install pytest | tail -1\n",
    "      - run: pytest -k 'a|b'\n",
    "      - run: |\n          # pytest | tee log.txt\n          true\n",
    "      - run: git ls-files | xargs pytest\n",
    "      - run: pip list | grep pytest | head -1\n",
    "      - run: grep pytest requirements.txt | wc -l\n",
    "      - run: npm install test | tail -1\n",
    "      - run: |\n          cat <<'EOF' > s.md\n          | Unit | pytest -q |\n          pytest | x\n          EOF\n",
    "      - run: |\n          case $T in\n            pytest|tox) run_check ;;\n          esac\n",
    "      - run: |\n          pytest -q | tee log.txt\n          exit ${PIPESTATUS[0]}\n",
    "      - uses: actions/checkout@v4\n",
])
def test_piped_test_leaves_safe_steps_alone(toolcache, step):
    toolcache.add(".gitea/workflows/ci.yml", _steps(step))
    assert toolcache.check(["spore"], TOKEN) == []


def test_piped_test_reads_the_default_shell(toolcache):
    piped = "      - run: pytest | tee log.txt\n"
    toolcache.add(".gitea/workflows/a.yml", _steps(piped, top="defaults: {run: {shell: bash}}\n"))
    assert toolcache.check(["spore"], TOKEN) == []
    toolcache.add(".gitea/workflows/b.yml", _steps(piped, top="defaults: {run: {shell: sh}}\n"))
    assert len(toolcache.check(["spore"], TOKEN)) == 1


@pytest.mark.parametrize("content", [b"jobs: [", b"jobs: [a, b]\n", b"- a\n", b"jobs: {unit: {steps: [text]}}\n", b"\xff\xfe\x00"])
def test_piped_test_odd_file_is_a_finding_and_the_audit_goes_on(toolcache, content):
    toolcache.add(".gitea/workflows/a.yml", content)
    toolcache.add(".gitea/workflows/b.yml", MOUNT)
    findings = toolcache.check(["spore"], TOKEN)
    assert findings[0] == "piped-test: spore:.gitea/workflows/a.yml can't be read as a workflow"
    assert findings[1].startswith("toolcache: spore:.gitea/workflows/b.yml")


@pytest.mark.parametrize("bad", ["  other:\n", "  other: {steps: [text]}\n", "  other: {steps: [{run: true}]}\n",
                                 "  2026-01-01: {}\n"])
def test_piped_test_one_odd_job_does_not_hide_another(toolcache, bad):
    toolcache.add(".gitea/workflows/ci.yml", _steps("      - run: pytest | tee log.txt\n") + bad.encode())
    findings = toolcache.check(["spore"], TOKEN)
    assert any("job unit pipes `pytest`" in line for line in findings)


def test_piped_test_alias_bomb_is_stopped(toolcache):
    lines = ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"]
    lines += [f"a{n}: &a{n} [" + ",".join([f"*a{n - 1}"] * 10) + "]" for n in range(1, 10)]
    toolcache.add(".gitea/workflows/a.yml", "\n".join(lines).encode())
    assert toolcache.check(["spore"], TOKEN) == ["piped-test: spore:.gitea/workflows/a.yml can't be read as a workflow"]


def test_piped_test_without_pyyaml_is_one_finding(toolcache, monkeypatch, tmp_path):
    """dma64's system Python has no PyYAML: a finding for each workflow would be about a hundred a night."""
    from scripts import qf_drift_audit as drift

    monkeypatch.setattr(drift, "ROOT", tmp_path)
    monkeypatch.setattr(drift.sys, "executable", str(tmp_path / "no-python"))
    toolcache.add(".gitea/workflows/a.yml", b"jobs: {}\n")
    toolcache.add(".gitea/workflows/b.yml", b"jobs: {}\n")
    assert toolcache.check(["spore"], TOKEN) == [
        "piped-test: workflows not checked, no Python here has PyYAML (run `uv sync --inexact`)"]


def test_piped_test_reader_gets_no_token(monkeypatch, tmp_path):
    from scripts import qf_drift_audit as drift

    fake = tmp_path / ".venv/bin/python"
    fake.parent.mkdir(parents=True)
    fake.write_text('#!/bin/sh\necho "\\"token=$GITEA_TOKEN\\""\n')
    fake.chmod(0o755)
    monkeypatch.setattr(drift, "ROOT", tmp_path)
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    assert drift.read_yaml(b"") == "token="


def test_gitea_json_repo_url(monkeypatch):
    from scripts import qf_drift_audit as drift

    def open_request(request, timeout):
        assert request.full_url == "https://gitea.test/api/v1/repos/team/spore"
        return BytesIO(b"{}")

    monkeypatch.setenv("QF_DRIFT_GITEA", "https://gitea.test/")
    monkeypatch.setattr(drift, "build_opener", lambda _: SimpleNamespace(open=open_request))
    assert drift.gitea_json("team/spore", "", TOKEN, "unreadable") == {}


def test_update_then_no_drift(audit, gitea):
    audit.seed()
    for directory in (audit.baseline, audit.baseline / "protections"):
        assert directory.stat().st_mode & 0o777 == 0o700
    saved = (audit.baseline / "protections/spore.json").read_text()
    assert "created_at" not in saved and "updated_at" not in saved
    audit.rules["spore"][0]["updated_at"] = "new"
    result = audit.run()
    assert result.returncode == 0 and "no drift" in result.stdout
    assert len(audit.requests) == 9
    assert len(audit.log.read_text().splitlines()) == 2
    assert "OK findings=0" in audit.log.read_text()


def test_overdue_risk_review_is_drift(audit, gitea):
    audit.seed()
    (audit.root / "review/quality-framework/RISK-REGISTER.md").write_text(
        risk_table(("R1", "2026-01-01", "2099-01-01"), ("R2", "2000-01-01", "2000-01-02")))
    result = audit.run()
    assert result.returncode == 1
    assert "risk register: R2 review overdue since 2000-01-02" in result.stdout
    assert "R1" not in result.stdout and "private risk text" not in result.stdout
    assert "DRIFT findings=1" in audit.log.read_text()


def test_missing_risk_register_is_drift(audit, gitea):
    audit.seed()
    (audit.root / "review/quality-framework/RISK-REGISTER.md").unlink()
    result = audit.run()
    assert result.returncode == 1 and "risk register missing" in result.stdout


@pytest.mark.parametrize("text, finding", [
    (risk_table(("R1", "2026-01-01", "2026-01-01")), "R1 review date is not after its accepted date"),
    (risk_table(("R1", "2026-1-1", "2027-01-01")), "R1 has a date that isn't YYYY-MM-DD"),
    (risk_table(("R1", "2026-01-01", "2027-01-01"), ("R1", "2026-01-01", "2027-01-01")),
     "R1 has a bad or duplicate id"),
    (risk_table(("X9", "2026-01-01", "2027-01-01")), "line 5 has a bad or duplicate id"),
    (RISK_HEADER + "| R1 | text | | manager | 2026-01-01 | 2027-01-01 | LOG |\n",
     "R1 needs 7 non-empty fields"),
    (RISK_HEADER, "risk register is empty"),
    ("no table here\n", "risk register has no table with the expected columns"),
])
def test_risk_register_bad_rows(tmp_path, text, finding):
    from datetime import date
    check = runpy.run_path(str(ROOT / "scripts/qf_drift_audit.py"))["check_risk_register"]
    path = tmp_path / "RISK-REGISTER.md"
    path.write_text(text)
    findings = check(path, date(2026, 6, 1))
    assert any(f.endswith(finding) for f in findings), findings
    assert not any("private risk text" in f for f in findings)


def test_risk_register_default_is_private(monkeypatch):
    # The rows describe attack surface: review/ is gitignored, docs/ mirrors publicly.
    monkeypatch.delenv("QF_DRIFT_RISK_REGISTER", raising=False)
    path = runpy.run_path(str(ROOT / "scripts/qf_drift_audit.py"))["risk_register"]()
    assert path == ROOT / "review/quality-framework/RISK-REGISTER.md"
    assert "docs" not in path.relative_to(ROOT).parts
    ignored = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "--no-index", "-q",
                              str(path.relative_to(ROOT))])
    assert ignored.returncode == 0


def test_public_format_doc_has_no_rows():
    text = (ROOT / "docs/RISK-REGISTER.md").read_text()
    assert not re.search(r"^\|\s*R[0-9]+\s*\|", text, re.M)


def test_private_risk_register_parses_when_present():
    from datetime import date
    path = ROOT / "review/quality-framework/RISK-REGISTER.md"
    if not path.is_file():
        pytest.skip("no private register on this host")
    check = runpy.run_path(str(ROOT / "scripts/qf_drift_audit.py"))["check_risk_register"]
    assert check(path, date(2026, 12, 14)) == []


def test_changed_keys_only_and_baseline_unchanged(audit, gitea):
    audit.seed()
    timestamps = {path: path.stat().st_mtime_ns for path in audit.baseline.rglob("*")}
    audit.rules[REFINERY][0].update(enable_status_check=False, status_check_contexts=["private-check"])
    result = audit.run()
    assert result.returncode == 1
    assert f"{REFINERY} main: changed keys: enable_status_check, status_check_contexts" in result.stdout
    assert "private-check" not in result.stdout + result.stderr
    assert {path: path.stat().st_mtime_ns for path in timestamps} == timestamps
    assert "DRIFT findings=1" in audit.log.read_text()


@pytest.mark.parametrize("value", [False, None, "", [], 0, True])
def test_upgrade_field(audit, gitea, value):
    audit.seed()
    audit.rules["spore"][0]["upgrade_field"] = value
    result = audit.run()
    assert result.returncode == int(value is True)
    assert ("upgrade_field" in result.stdout) == (value is True)


def test_rule_added_and_removed(audit, gitea):
    audit.rules["spore"].append({"rule_name": "release"})
    audit.seed()
    audit.rules["spore"][1] = {"rule_name": "develop"}
    result = audit.run()
    assert result.returncode == 1
    assert result.stdout.splitlines() == ["NEW: spore develop: rule added", "NEW: spore release: rule removed"]


def test_set_reordering(audit, gitea):
    audit.seed()
    main = audit.rules["spore"][0]
    main["status_check_contexts"] = ["lint", "ci", "lint"]
    main["merge_whitelist_usernames"].reverse()
    main["protected_file_patterns"] = " ; ".join(reversed(PATTERNS.split(";")))
    result = audit.run("--check")
    assert result.returncode == 0 and "no drift" in result.stdout


def test_main_safety_checks_even_with_matching_baseline(audit, gitea):
    audit.rules[REFINERY][0].update(
        rule_name="fallback", branch_name="main", protected_file_patterns=PATTERNS,
        enable_push=True, enable_force_push=True, block_admin_merge_override=False,
    )
    audit.seed()
    result = audit.run()
    assert result.returncode == 1
    for key in ("protected_file_patterns", "enable_push", "enable_force_push", "block_admin_merge_override"):
        assert key in result.stdout
    assert "changed keys" not in result.stdout
    assert "docs/quality-framework/**" not in result.stdout


def test_runner_added(audit, gitea):
    audit.seed()
    with audit.runners.open("a") as rows:
        rows.write("2|new-runner|42|0|private-label\n")
    result = audit.run()
    assert result.returncode == 1
    assert result.stdout == "NEW: runners: +1 -0 (names: new-runner)\n"


def test_http_error(audit, gitea):
    audit.seed()
    audit.failures["spore"] = 401
    result = audit.run()
    assert result.returncode == 1 and "spore protections unreadable: HTTP 401" in result.stdout
    assert "FAIL findings=0" in audit.log.read_text()


def test_runner_error(audit, gitea):
    audit.seed()
    audit.command.write_text(f"echo {TOKEN} >&2\nexit 1\n")
    result = audit.run()
    assert result.returncode == 1 and "runners unreadable: exit 1" in result.stdout


def test_missing_baseline(audit):
    result = audit.run()
    assert result.returncode == 1 and "no baseline; run --update-baseline" in result.stdout
    assert not audit.baseline.exists()


def test_empty_token_and_usage(audit):
    audit.env["GITEA_TOKEN"] = ""
    result = audit.run(wrapper=True)
    assert result.returncode == 1 and "GITEA_TOKEN is required" in result.stdout
    assert audit.run("--check", "--update-baseline").returncode == 2
    assert not audit.requests


def test_token_file(audit):
    (audit.root / "scripts/qf_drift_audit.py").write_text(
        f"import os, sys\nsys.exit(os.environ.get('GITEA_TOKEN') != {TOKEN!r})\n")
    del audit.env["GITEA_TOKEN"]
    path = audit.root / ".config/quality-framework/drift-token"
    path.parent.mkdir(parents=True)
    path.write_text(TOKEN + "\n")
    path.chmod(0o600)
    assert audit.run("--check", wrapper=True).returncode == 0
    custom = audit.root / "custom token"
    path.rename(custom)
    (audit.root / "config/qf-onboard.toml").write_text(f'drift_token = "{custom}"\n')
    assert audit.run("--check", wrapper=True).returncode == 0
    custom.write_text("wrong")
    audit.env["GITEA_TOKEN"] = TOKEN
    assert audit.run("--check", wrapper=True).returncode == 0
    del audit.env["GITEA_TOKEN"]
    custom.unlink()
    git = audit.root / "git"
    git.write_text(f"#!/bin/sh\necho password={TOKEN}\n")
    git.chmod(0o700)
    audit.env["PATH"] = str(audit.root) + ":" + audit.env["PATH"]
    result = audit.run(wrapper=True)
    assert result.returncode == 1 and "drift token missing" in result.stdout
    (audit.root / "config/qf-onboard.toml").write_text("")
    assert audit.run("--check", wrapper=True).returncode == 0


def test_failure_alert(audit):
    audit.env["GITEA_TOKEN"] = ""
    for args in [(), ("--check",)]:
        assert audit.run(*args, wrapper=True).returncode == 1
    assert len(read_alerts(audit)) == 2
    assert all("FAIL" in msg and "GITEA_TOKEN is required" in msg for msg in read_alerts(audit))


def test_failure_delivery_error(audit):
    audit.env.update(GITEA_TOKEN="", QF_DRIFT_ALERT="false")
    assert "alert delivery failed" in audit.run(wrapper=True).stderr


def test_wrapper_alerts_once_and_check_and_update_drift_are_quiet(audit, gitea):
    audit.seed()
    audit.rules["spore"][0].update({f"changed_{i:04}": True for i in range(100)})
    result = audit.run(wrapper=True)
    assert result.returncode == 1
    message, end = audit.alerts.read_text().split("\0")
    assert not end and len(message) <= 1000
    assert message.startswith("QF drift audit: spore main: changed keys:")
    assert message.endswith("… Log: state/qf-drift-audit.log")
    assert audit.run("--check", wrapper=True).returncode == 1
    audit.failures["spore"] = 401
    assert audit.run("--update-baseline", wrapper=True).returncode == 1
    assert len(read_alerts(audit)) == 2
    assert "401" in read_alerts(audit)[1]


def read_alerts(audit):
    *messages, end = audit.alerts.read_text().split("\0")
    assert end == ""
    return messages


def test_new_finding_alerts_once_then_persists(audit, gitea):
    audit.seed()
    audit.rules["spore"][0]["enable_status_check"] = False
    assert audit.run(wrapper=True).returncode == 1
    first, = read_alerts(audit)
    assert first.startswith("QF drift audit: spore main: changed keys:")
    assert "NEW: " not in first

    assert audit.run(wrapper=True).returncode == 1
    previous, second = read_alerts(audit)
    assert previous == first
    assert second.startswith("QF drift audit: DRIFT persists: 1 finding(s)")


def test_a_finding_that_was_not_delivered_is_named_again(audit, gitea):
    audit.seed()
    audit.rules["spore"][0]["enable_status_check"] = False
    works = audit.env["QF_DRIFT_ALERT"]
    audit.env["QF_DRIFT_ALERT"] = "false"
    assert audit.run(wrapper=True).returncode == 1
    audit.env["QF_DRIFT_ALERT"] = works
    assert audit.run(wrapper=True).returncode == 1
    told, = read_alerts(audit)
    assert told.startswith("QF drift audit: spore main: changed keys:")


@pytest.mark.parametrize("code", [1, 2, 137])
def test_an_audit_that_dies_without_an_answer_alerts(audit, gitea, code):
    (audit.root / "scripts/qf_drift_audit.py").write_text(f"raise SystemExit({code})\n")
    assert audit.run(wrapper=True).returncode == 1
    told, = read_alerts(audit)
    assert f"exit code {code} and no answer" in told


def test_only_the_new_finding_alerts(audit, gitea):
    audit.seed()
    audit.rules["spore"][0]["enable_status_check"] = False
    assert audit.run(wrapper=True).returncode == 1
    first, = read_alerts(audit)
    assert first.startswith("QF drift audit: spore main: changed keys:")

    with audit.runners.open("a") as rows:
        rows.write("2|new-runner|42|0|private-label\n")
    assert audit.run(wrapper=True).returncode == 1
    previous, second = read_alerts(audit)
    assert previous == first
    assert second.startswith("QF drift audit: runners: +1")
    assert "spore" not in second


def test_resolved_then_recurring_alerts_again(audit, gitea):
    audit.seed()
    main = audit.rules["spore"][0]
    main["enable_status_check"] = False
    assert audit.run(wrapper=True).returncode == 1
    first, = read_alerts(audit)
    assert audit.alerted.is_file()

    main["enable_status_check"] = True
    assert audit.run(wrapper=True).returncode == 0
    assert read_alerts(audit) == [first]
    assert not audit.alerted.exists()

    main["enable_status_check"] = False
    result = audit.run(wrapper=True)
    assert result.returncode == 1
    assert result.stdout.startswith("NEW: spore main: changed keys:")
    previous, recurring = read_alerts(audit)
    assert previous == first
    assert recurring.startswith("QF drift audit: spore main: changed keys:")


def test_check_and_update_leave_state_alone(audit, gitea):
    audit.seed()
    audit.rules["spore"][0]["enable_status_check"] = False
    result = audit.run("--check")
    assert result.returncode == 1
    assert "spore main: changed keys:" in result.stdout
    assert "NEW: " not in result.stdout
    assert not audit.alerted.exists()

    audit.alerted.write_text("previous finding\n")
    audit.seed()
    assert audit.alerted.read_text() == "previous finding\n"


def test_many_new_findings_give_one_alert(audit, gitea):
    audit.seed()
    branches = [f"release-{i:02}" for i in range(12)]
    audit.rules["spore"].extend({"rule_name": name} for name in branches)
    result = audit.run(wrapper=True)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [f"NEW: spore {name}: rule added" for name in branches]
    message, = read_alerts(audit)
    assert message.startswith("QF drift audit: 12 new findings. The first: spore release-00: rule added")
    assert message.endswith("Log: state/qf-drift-audit.log")


def test_under_cron_the_log_has_every_finding_once(audit, gitea):
    """The alert names only the first finding and sends the reader to the log, which had nothing but counts."""
    audit.seed()
    audit.rules["spore"].extend({"rule_name": f"release-{i:02}"} for i in range(3))
    with audit.log.open("a") as log:      # as the cron line does: >> LOG 2>&1
        done = subprocess.run(["bash", str(audit.root / "scripts/qf-drift-audit.sh")], cwd=audit.root, env=audit.env,
                              stdout=log, stderr=log, timeout=10, check=False)
    assert done.returncode == 1
    text = audit.log.read_text()
    assert [text.count(f"NEW: spore release-{i:02}: rule added") for i in range(3)] == [1, 1, 1]
    assert TOKEN not in text


def test_alerted_unlink_failure(tmp_path, monkeypatch, capsys):
    from scripts import qf_drift_audit as drift

    monkeypatch.setattr(sys, "argv", ["audit"])
    monkeypatch.setattr(drift, "audit", lambda *args: ([], 0, 0, 0))
    monkeypatch.setattr(drift, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(drift, "LOG", tmp_path / "audit.log")
    (tmp_path / "alerted-findings.txt").mkdir()
    assert drift.main() == 1
    assert "alerted-findings state could not be cleared" in capsys.readouterr().out


def test_state_unwritable_alerts_everything(audit, gitea):
    audit.seed()
    audit.rules["spore"][0]["enable_status_check"] = False
    audit.alerted.mkdir()
    result = audit.run()
    assert result.returncode == 1
    assert result.stdout.startswith("NEW: spore main")
    assert result.stdout.splitlines()[-1] == (
        "alerted-findings state could not be written; every finding counts as new"
    )


def test_wrapper_print_cron(audit):
    result = audit.run("--print-cron", wrapper=True)
    assert result.returncode == 0
    assert result.stdout == (
        f"30 5 * * * PATH=/usr/local/bin:/usr/bin:/bin bash {audit.root}/scripts/qf-drift-audit.sh "
        f">> {audit.log} 2>&1 # qf-drift-audit\n"
    )
    assert not audit.requests and not audit.log.exists()


@pytest.mark.parametrize("branch", ["master", "trunk"])
def test_master_or_trunk_rule_counts_as_the_protected_trunk(audit, gitea, branch):
    """forge-locks.sh protects master/trunk where a repo has no main; the audit accepts that rule."""
    audit.rules["spore"][0]["rule_name"] = branch
    audit.seed()
    result = audit.run("--check")
    assert result.returncode == 0, result.stdout
    assert "missing protection rule" not in result.stdout

    audit.rules["spore"][0]["enable_force_push"] = True
    audit.seed()
    result = audit.run("--check")
    assert result.returncode == 1
    assert f"spore {branch}: force push permitted (enable_force_push)" in result.stdout


def test_main_wins_over_master_and_missing_names_all_targets(audit, gitea):
    weak = dict(audit.rules["spore"][0], rule_name="master", enable_force_push=True)
    audit.rules["spore"].append(weak)
    audit.seed()
    result = audit.run("--check")
    assert result.returncode == 0, result.stdout          # main is judged; the weaker master rule is not

    audit.rules["spore"] = [dict(audit.rules["spore"][0], rule_name="release")]
    audit.seed()
    result = audit.run("--check")
    assert result.returncode == 1
    assert "spore main: missing protection rule (looked for main, master, trunk)" in result.stdout


def test_config_file_selects_baseline_repos(audit, gitea):
    config = audit.root / "config"
    (config / "qf-drift-repos.txt").write_text("# locked repos\nspore\njigsaw # note\n")
    audit.env.pop("QF_DRIFT_REPOS", None)
    audit.rules["jigsaw"] = [dict(audit.rules["spore"][0])]

    audit.seed()

    assert {path.name for path in (audit.baseline / "protections").iterdir()} == {
        "spore.json", "jigsaw.json",
    }
    assert sorted(path for _, path, _ in audit.requests) == [
        "/api/v1/repos/bill/jigsaw/branch_protections",
        "/api/v1/repos/bill/spore/branch_protections",
    ]


def test_env_repo_list_overrides_config_file(audit, gitea):
    config = audit.root / "config"
    (config / "qf-drift-repos.txt").write_text("jigsaw\n")
    audit.rules["jigsaw"] = [dict(audit.rules["spore"][0])]
    audit.env["QF_DRIFT_REPOS"] = f"{REFINERY},spore"

    audit.seed()

    assert {path.name for path in (audit.baseline / "protections").iterdir()} == {
        f"{REFINERY}.json", "spore.json",
    }


def test_comments_only_config_falls_back_to_default_repos(audit, gitea):
    config = audit.root / "config"
    (config / "qf-drift-repos.txt").write_text("# locked repos\n  # no entries\n")
    audit.env.pop("QF_DRIFT_REPOS", None)

    audit.seed()

    assert {path.name for path in (audit.baseline / "protections").iterdir()} == {
        f"{REFINERY}.json", "spore.json",
    }


def test_real_config_lists_55_unique_valid_repos(monkeypatch):
    monkeypatch.delenv("QF_DRIFT_REPOS", raising=False)
    configured_repos = runpy.run_path(str(ROOT / "scripts" / "qf_drift_audit.py"))["configured_repos"]

    repos = configured_repos()

    assert len(repos) == len(set(repos)) == 55  # the 34 forge-locked repos + mtw2-public + 20 from qfonboard 2026-12-20
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+", repo) for repo in repos)
    assert {REFINERY, "spore", "jigsaw"} <= set(repos)


@pytest.mark.parametrize(("vendor", "expected", "code"), [
    ({"check.sh": b"reference", "lib/a.py": b"helper"}, "no drift", 0),
    ({"check.sh": b"other", "lib/a.py": b"helper"}, "changed: check.sh", 1),
    ({"check.sh": b"reference", "lib/a.py": b"helper", "extra": b""}, "added: extra", 1),
    ({"check.sh": b"reference"}, "removed: lib/a.py", 1),
    ({"check.sh": ("100644", b"reference"), "lib/a.py": b"helper"},
     "changed: check.sh (mode 100755 -> 100644)", 1),
    ({"check.sh": ("120000", b"reference"), "lib/a.py": b"helper"},
     "changed: check.sh (mode 100755 -> 120000)", 1),
    ({}, "not vendored yet", 0),
    ({}, "removed: check.sh, lib/a.py", 1),
])
def test_vendored_gates(audit, monkeypatch, capsys, vendor, expected, code):
    api = {
        f"/api/v1/repos/bill/{repo}/branch_protections": rules
        for repo, rules in audit.rules.items()
    }

    def open_request(request, timeout):
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"token {TOKEN}"
        url = urlsplit(request.full_url)
        path = url.path + ("?" + url.query if url.query else "")
        return BytesIO(json.dumps(api[path]).encode())

    for key, value in audit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("QF_DRIFT_REPOS", raising=False)
    script = audit.root / "scripts/qf_drift_audit.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "check_toolcache", lambda repos, token: [])
    monkeypatch.setitem(main.__globals__, "inventory", lambda token: [])
    monkeypatch.setitem(main.__globals__, "build_opener", lambda _: SimpleNamespace(open=open_request))
    monkeypatch.setattr(sys, "argv", [str(script), "--update-baseline"])
    assert main() == 0
    capsys.readouterr()
    for repo, subpath, files in (
        (f"bill/{REFINERY}", "docs/quality-framework/gates",
         {"lib/a.py": b"helper", "check.sh": b"reference"}),
        ("qf-canary/qf-restore-canary", "custom/gates", vendor),
    ):
        endpoint = f"/api/v1/repos/{repo}/git"
        entries = []
        for index, (path, content) in enumerate(files.items()):
            sha = str(index)
            mode = "100755" if path.endswith(".sh") else "100644"
            if isinstance(content, tuple):
                mode, content = content
            entries.append({"path": f"{subpath}/{path}", "type": "blob", "sha": sha, "mode": mode})
            api[f"{endpoint}/blobs/{sha}"] = {
                "encoding": "base64", "content": b64encode(content).decode(),
            }
        tree_path = f"{endpoint}/trees/main?recursive=1"
        if repo == f"bill/{REFINERY}":
            api[tree_path] = {"tree": entries[:1], "truncated": True, "sha": "tree", "page": 1}
            api[f"{tree_path}&page=2"] = {
                "tree": entries[1:], "truncated": False, "sha": "tree", "page": 2,
            }
        else:
            api[tree_path] = {"tree": entries, "truncated": False}
    target = "qf-canary/qf-restore-canary=custom/gates"
    if not vendor and code:
        config = audit.root / "config"
        (config / "qf-drift-vendored.txt").write_text(f"{target}\n")
        monkeypatch.setattr(sys, "argv", [str(script)])
    else:
        monkeypatch.setattr(sys, "argv", [str(script), "--vendored", target])
    assert main() == code
    output = capsys.readouterr().out
    assert expected in output
    assert "reference" not in output and "other" not in output
    if code:
        assert "vendored gate mismatch" in output


@pytest.mark.parametrize("unreadable", [False, True])
def test_missing_or_unreadable_vendored_manifest_alerts(audit, unreadable):
    manifest = audit.root / "config/qf-drift-vendored.txt"
    manifest.unlink()
    if unreadable:
        manifest.mkdir()
    result = audit.run(wrapper=True)
    assert result.returncode == 1
    assert "config/qf-drift-vendored.txt unreadable" in audit.alerts.read_text()
    assert "FAIL findings=0" in audit.log.read_text()


def test_unreadable_governed_repo_is_an_audit_error(audit, monkeypatch, capsys):
    target = "qf-canary/qf-restore-canary"
    (audit.root / "config/qf-drift-vendored.txt").write_text(target + "\n")
    source = f"/api/v1/repos/bill/{REFINERY}/git"
    api = {
        **{f"/api/v1/repos/bill/{repo}/branch_protections": rules
           for repo, rules in audit.rules.items()},
        f"{source}/trees/main": {
            "tree": [{"path": "docs/quality-framework/gates/check.sh", "type": "blob",
                      "sha": "ref", "mode": "100755"}], "truncated": False,
        },
        f"{source}/blobs/ref": {"encoding": "base64", "content": "YQ=="},
    }

    def open_request(request, timeout):
        path = urlsplit(request.full_url).path
        if path == f"/api/v1/repos/{target}/git/trees/main":
            raise HTTPError(request.full_url, 403, "Forbidden", {}, BytesIO())
        return BytesIO(json.dumps(api[path]).encode())

    for key, value in audit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("QF_DRIFT_REPOS", raising=False)
    script = audit.root / "scripts/qf_drift_audit.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "build_opener", lambda _: SimpleNamespace(open=open_request))
    monkeypatch.setattr(sys, "argv", [str(script), "--update-baseline"])
    assert main() == 0
    capsys.readouterr()

    monkeypatch.setattr(sys, "argv", [str(script)])
    assert main() == 1
    assert capsys.readouterr().out.strip() == f"{target} main gate files unreadable: HTTP 403"
    assert "FAIL findings=0" in audit.log.read_text()


@pytest.fixture
def mirrors(audit, monkeypatch, capsys):
    for key, value in audit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("QF_DRIFT_REPOS", raising=False)
    script = audit.root / "scripts/qf_drift_audit.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "check_toolcache", lambda repos, token: [])
    monkeypatch.setitem(main.__globals__, "inventory", lambda token: [])
    api = {f"/api/v1/repos/bill/{repo}/branch_protections": rules
           for repo, rules in audit.rules.items()}

    def open_request(request, timeout):
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"token {TOKEN}"
        url = urlsplit(request.full_url)
        path = url.path + ("?" + url.query if url.query else "")
        audit.requests.append(path)
        response = api[path]
        if isinstance(response, int):
            raise HTTPError(request.full_url, response, TOKEN, {}, BytesIO(TOKEN.encode()))
        return BytesIO(json.dumps(response).encode())

    monkeypatch.setitem(main.__globals__, "build_opener", lambda _: SimpleNamespace(open=open_request))
    monkeypatch.setattr(sys, "argv", [str(script), "--update-baseline"])
    assert main() == 0
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", [str(script)])

    def check(live, listed, config="team/project # enrolled"):
        (audit.root / "config/qf-drift-mirrors.txt").write_text("# repos\n" + config)
        base = "/api/v1/repos/team/project"
        api[base + "/push_mirrors"] = live if isinstance(live, int) else [
            {"remote_address": address} for address in live]
        api[base + "/contents/.quality/mirrors.txt?ref=main"] = (
            listed if isinstance(listed, int) else {"content": b64encode(listed.encode()).decode()})
        code = main()
        output = capsys.readouterr()
        assert TOKEN not in output.out + output.err + audit.log.read_text()
        return code, output.out.strip()

    return check


def test_equal_mirrors(mirrors):
    assert mirrors(["github.com/x/y", "git.org/a/b"], "git.org/a/b\ngithub.com/x/y") == (0, "no drift")


def test_mirror_normalization_and_comments(mirrors):
    live = ["https://user:tok@GitHub.COM/X/Y.git/"]
    assert mirrors(live, "\n # ignore\ngithub.com/X/Y # note\ngithub.com/X/Y\n") == (0, "no drift")
    assert mirrors(live, "github.com/x/y") == (
        1, "NEW: mirror drift team/project: live not in mirrors.txt: github.com/X/Y; listed but not live: github.com/x/y")


@pytest.mark.parametrize("listed", ["", 404])
def test_live_mirror_missing_from_file(audit, mirrors, listed):
    assert mirrors(["https://user:tok@GitHub.com/x/y.git/"], listed) == (
        1, "NEW: mirror drift team/project: live not in mirrors.txt: github.com/x/y; listed but not live: -")
    assert "DRIFT findings=1" in audit.log.read_text()


def test_listed_mirror_missing_from_live(mirrors):
    assert mirrors([], "github.com/x/y") == (
        1, "NEW: mirror drift team/project: live not in mirrors.txt: -; listed but not live: github.com/x/y")


@pytest.mark.parametrize("code", [401, 403])
def test_mirror_admin_read_error(audit, mirrors, code):
    assert mirrors(code, "") == (1, "token lacks admin read for team/project")
    assert "FAIL findings=0" in audit.log.read_text()


def test_empty_mirror_config(audit, mirrors):
    assert mirrors(403, "", config="") == (0, "no drift")
    assert all(path.endswith("/branch_protections") for path in audit.requests)


def test_mirror_invalid_address(mirrors):
    assert mirrors(["private raw data"], "") == (1, "team/project push mirrors unreadable")


def _public(monkeypatch, gitea_mirrors=()):
    from scripts import qf_drift_audit as drift

    def gitea_json(repo, path, token, section):  # Gitea's mirror list must not matter any more
        return [{"remote_address": address} for address in gitea_mirrors]
    monkeypatch.setattr(drift, "gitea_json", gitea_json)
    return drift


@pytest.mark.parametrize("heads, finding", [
    (["main"], None),
    (["main", "master"], None),
    (["main", "qf/q81-risk-register", "fix/x"],
     "public mirror github.com/someone/proj has 2 non-main head(s): fix/x, qf/q81-risk-register"),
])
def test_public_mirror_heads(monkeypatch, heads, finding):
    drift = _public(monkeypatch)
    asked = []
    findings, info = drift.check_public_heads(["github.com/someone/proj"],
                                              heads=lambda a: asked.append(a) or heads)
    assert asked == ["github.com/someone/proj"]
    assert findings == ([finding] if finding else []) and info == []


def test_stray_heads_found_with_no_gitea_mirror(monkeypatch, tmp_path):
    # After the cutover Gitea has no push mirror; GitHub can still hold stray heads (manager, q87 part 2).
    drift = _public(monkeypatch, gitea_mirrors=())
    listed = tmp_path / "public.txt"
    listed.write_text("# comment\nhttps://github.com/someone/proj.git\n")
    monkeypatch.setattr(drift, "PUBLIC_MIRRORS_FILE", listed)
    findings, _ = drift.check_public_heads(drift.configured_public_mirrors(),
                                           heads=lambda a: ["main", "qf/old"])
    assert findings == ["public mirror github.com/someone/proj has 1 non-main head(s): qf/old"]


def test_public_heads_unreadable_or_unknown_host_is_info_not_drift(monkeypatch):
    drift = _public(monkeypatch)
    findings, info = drift.check_public_heads(["github.com/someone/private", "git.example/x/y"],
                                              heads=lambda a: None)
    assert findings == []
    assert info == ["public heads unreadable: github.com/someone/private",
                    "public heads not checked for git.example/x/y: not a known public host"]


def test_public_heads_is_anonymous(monkeypatch):
    from scripts import qf_drift_audit as drift
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(argv=argv, env=kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, "abc\trefs/heads/main\ndef\trefs/heads/qf/x\n", "")
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    monkeypatch.setattr(drift.subprocess, "run", fake_run)
    assert drift.public_heads("github.com/someone/proj") == ["main", "qf/x"]
    assert seen["argv"][:3] == ["git", "-c", "credential.helper="]
    assert seen["argv"][-1] == "https://github.com/someone/proj.git"
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and "GITEA_TOKEN" not in seen["env"]


def test_shipped_public_mirror_list(monkeypatch):
    from scripts import qf_drift_audit as drift
    monkeypatch.setattr(drift, "PUBLIC_MIRRORS_FILE", ROOT / "config/qf-public-mirrors.txt")
    [address] = drift.configured_public_mirrors()
    assert address.startswith("github.com/") and address.endswith("/Uncle-J-s-Refinery")


@pytest.fixture(autouse=True)
def no_public_mirror_list(monkeypatch, tmp_path_factory):
    # In-process audit tests must not reach the real Gitea/GitHub through the shipped list.
    from scripts import qf_drift_audit as drift
    monkeypatch.setattr(drift, "PUBLIC_MIRRORS_FILE", tmp_path_factory.mktemp("pm") / "absent.txt")


def test_approver_anchors(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift
    from scripts.qf_approver import client
    from unittest.mock import Mock

    monkeypatch.setenv("QF_DRIFT_STATE", str(tmp_path))
    verify = Mock(return_value={"ok": False, "error": "head mismatch"})
    monkeypatch.setattr(client, "verify", verify)
    path = tmp_path / "approver-anchors.log"
    assert drift.check_approver() == []
    path.touch()
    assert drift.check_approver() == []
    verify.assert_not_called()
    path.write_text("1 aaaaaaaaaaaa first\n2 123456abcdef last\n")
    assert drift.check_approver() == ["approver log mismatch: head mismatch"]
    verify.assert_called_once_with("123456abcdef", 2)
    verify.side_effect = TimeoutError()
    assert drift.check_approver() == ["approver unreachable"]


@pytest.fixture
def nightly(audit, monkeypatch, capsys):
    from scripts import qf_drift_audit as drift

    monkeypatch.setattr(drift, "inventory_get", lambda token, path:
                        [{"name": "main", "commit": {"id": "abc"}}] if "/branches?" in path else [{}])
    for key, value in audit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(drift, "LOG", audit.log)
    monkeypatch.setattr(drift, "configured_vendored", lambda: {})
    monkeypatch.setattr(drift, "configured_mirrors", lambda: [])
    monkeypatch.setattr(drift, "configured_repos", lambda: ["spore"])
    monkeypatch.setattr(drift, "inventory", lambda token: [])
    monkeypatch.setattr(drift, "live_rules", lambda repo, token: drift.parse_rules(audit.rules[repo]))
    monkeypatch.setattr(sys, "argv", ["audit", "--update-baseline"])
    assert drift.main() == 0
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["audit"])
    return drift


def test_dormant_discovery(nightly, monkeypatch):
    monkeypatch.setattr(nightly, "inventory", lambda token: [dict(name="old", default_branch="main")])
    monkeypatch.setattr(nightly, "inventory_get", lambda token, path:
                        [{"name": "main", "commit": {"id": "abc"}}] if path.endswith("page=1") else [])
    assert list(nightly.discovery({}, TOKEN)) == [
        "DORMANT REPO NOT GOVERNED: old — add to archive list in config/qf-onboard.toml or exempt it"]


def test_default_branch_fallback(nightly):
    rules = {"master": {"rule_name": "master"}}
    assert nightly.protected_rule(rules, None) == ("master", rules["master"])
    assert nightly.protected_rule(rules, "skillforge-v04") == ("skillforge-v04", None)


@pytest.mark.parametrize("key,unsafe,safe", [
    ("push_whitelist_usernames", ["alice", "Agent-Bot"], ["alice"]),
    ("push_whitelist_teams", ["writers"], []),
    ("push_whitelist_deploy_keys", True, False),
])
def test_push_exceptions(nightly, key, unsafe, safe):
    rule = nightly.protection_changes("fresh", {})
    rule.update(enable_push=True, enable_push_whitelist=True)
    rules = {"main": rule}
    rule[key] = unsafe
    assert any(key in line for line in nightly.compare_rules("fresh", rules, rules, "main"))
    assert nightly.protection_changes("fresh", rule) == {key: safe}
    rule[key] = safe
    assert not list(nightly.compare_rules("fresh", rules, rules, "main"))
    assert not nightly.protection_changes("fresh", rule)


def test_custom_default_branch(nightly, monkeypatch):
    monkeypatch.setattr(nightly, "check_toolcache", lambda *_: [])
    monkeypatch.setattr(nightly, "inventory", lambda token: [
        dict(name="spore", default_branch="skillforge-v04")])
    monkeypatch.setattr(nightly, "gitea_json", lambda *_: {"permission": "write"})
    monkeypatch.setattr(nightly, "live_rules", lambda *_: {
        "skillforge-v04": dict(enable_force_push=True), "main": dict(enable_force_push=False)})
    findings, *_ = nightly.audit(False, TOKEN)
    assert "spore skillforge-v04: force push permitted (enable_force_push)" in findings


def test_nightly_discovery(nightly, monkeypatch):
    monkeypatch.setattr(nightly, "check_toolcache", lambda *_: [])
    repos = [dict(name=name, default_branch="main", **flags) for name, flags in [
        ("spore", {}), ("fresh", {}), ("old", {"archived": True}),
        ("mirror", {"mirror": True}), ("upstream", {"fork": True}), ("qfmc-probe", {})]]
    monkeypatch.setattr(nightly, "inventory", lambda token: repos)
    rule = dict(enable_push=False, enable_force_push=False, block_admin_merge_override=True,
                protected_file_patterns=PATTERNS, enable_merge_whitelist=True,
                merge_whitelist_usernames=["bill", "qf-merger"])
    live = {"spore": {"main": rule}}

    def permission(repo, path, token, section):
        assert (repo, path, token) == ("bill/spore", "collaborators/agent-bot/permission", TOKEN)
        return {"permission": "read"}

    monkeypatch.setattr(nightly, "gitea_json", permission)
    assert "AGENT CANNOT PUSH: spore" in list(nightly.discovery(live, TOKEN))
    monkeypatch.setattr(nightly, "gitea_json", lambda *_: {"permission": "write"})
    assert list(nightly.discovery({"SPORE": live["spore"]}, TOKEN)) == [
        "NEW REPO NOT GOVERNED: fresh — run bash ~/qfonboard apply"]
    assert list(nightly.discovery(live, TOKEN)) == [
        "NEW REPO NOT GOVERNED: fresh — run bash ~/qfonboard apply"]
    monkeypatch.setattr(nightly, "live_rules", lambda repo, token: live[repo])
    findings, count, *_ = nightly.audit(False, TOKEN)
    assert "NEW: NEW REPO NOT GOVERNED: fresh — run bash ~/qfonboard apply" in nightly.mark_new(
        findings, count, TOKEN)
    live["spore"].clear()
    assert len(list(nightly.discovery(live, TOKEN))) == 2


def test_pending_list_pr_requires_live_protection(nightly, monkeypatch):
    monkeypatch.setattr(nightly, "check_toolcache", lambda *_: [])
    monkeypatch.setattr(nightly, "inventory", lambda token: [dict(name="fresh", default_branch="trunk")])
    (nightly.state_dir() / "qfonboard-tiers.json").write_text(json.dumps({"drift_list_add": ["fresh"]}))
    listed = nightly.live_rules
    rules = {"trunk": nightly.protection_changes("fresh", {})}
    monkeypatch.setattr(nightly, "live_rules", lambda repo, token: rules if repo == "fresh" else listed(repo, token))
    report, count, *_ = nightly.audit(False, TOKEN)
    assert report[count:].count("INFO: fresh pending list PR") == 1
    assert not any("fresh" in line for line in report[:count])
    rules.clear()
    assert list(nightly.discovery({"spore": {}}, TOKEN)) == [
        "NEW REPO NOT GOVERNED: fresh — run bash ~/qfonboard apply"]


def test_audit_toolcache_configured_repos(nightly, monkeypatch):
    from unittest.mock import Mock

    check = Mock(return_value=["toolcache: spore workflows unreadable"])
    monkeypatch.setattr(nightly, "check_toolcache", check, raising=False)
    findings, count, _, _ = nightly.audit(False, TOKEN)
    check.assert_called_once_with(["spore"], TOKEN)
    assert count == 1
    assert "toolcache: spore workflows unreadable" in findings


def test_nightly_approver_alert(audit, nightly, monkeypatch, capsys):
    from scripts.qf_approver import client

    drift = nightly
    monkeypatch.setattr(drift, "check_toolcache", lambda repos, token: [], raising=False)
    (audit.alerted.parent / "approver-anchors.log").write_text("1 123456abcdef now\n")
    monkeypatch.setattr(client, "verify", lambda head, seq: dict(ok=False, error="head mismatch"))
    assert drift.main() == 1
    assert capsys.readouterr().out == "NEW: approver log mismatch: head mismatch\n"
    assert audit.alerted.read_text() == "approver log mismatch: head mismatch\n"
    assert drift.main() == 1
    assert capsys.readouterr().out.startswith("DRIFT persists:")


# ---- q130: after X3, sudo must ask bill for a password ------------------------------------------------------------

def _qfx3_journal(state, applied):
    (state / "qfx3").mkdir(parents=True, exist_ok=True)
    (state / "qfx3" / "journal.json").write_text(json.dumps({"applied": applied} if applied else {"steps": {}}))


def _sudo(rc, stderr=""):
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return SimpleNamespace(returncode=rc, stderr=stderr)
    run.calls = calls
    return run


def test_sudo_check_is_silent_before_x3_and_after_undo(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift
    monkeypatch.setenv("QF_DRIFT_STATE", str(tmp_path))
    run = _sudo(0)   # NOPASSWD still there: fine before X3
    assert drift.check_sudo_password(run) == []
    _qfx3_journal(tmp_path, None)   # apply never finished, or undo renamed the journal away
    assert drift.check_sudo_password(run) == [] and not run.calls


@pytest.mark.parametrize("rc, stderr, want", [
    (0, "", "sudo runs without a password again"),
    (1, "sudo: a password is required\n", None),
    (1, "sudo: A Password Is Required\n", None),
    (1, "sudo: unable to resolve host x\nsudo: sorry, you must have a tty to run sudo\n", "inconclusive"),
    (1, "", "inconclusive"),
])
def test_sudo_check_after_x3(tmp_path, monkeypatch, rc, stderr, want):
    from scripts import qf_drift_audit as drift
    monkeypatch.setenv("QF_DRIFT_STATE", str(tmp_path))
    _qfx3_journal(tmp_path, 1766150000.0)
    run = _sudo(rc, stderr)
    got = drift.check_sudo_password(run)
    assert (got == []) if want is None else (len(got) == 1 and want in got[0]), got
    argv, kw = run.calls[0]
    assert argv == ["/usr/bin/sudo", "-n", "true"] and kw["stdin"] == subprocess.DEVNULL
    assert kw["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, "untranslated message, fixed PATH"


def test_sudo_check_failures_are_findings_not_silence(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift
    monkeypatch.setenv("QF_DRIFT_STATE", str(tmp_path))
    _qfx3_journal(tmp_path, 1766150000.0)

    def missing(argv, **kw):
        raise FileNotFoundError(argv[0])

    def hangs(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 20)

    assert drift.check_sudo_password(missing) == ["sudo check: /usr/bin/sudo missing"]
    assert drift.check_sudo_password(hangs) == ["sudo check: sudo -n true did not finish"]
    (tmp_path / "qfx3" / "journal.json").write_text("{broken")
    assert "journal unreadable" in drift.check_sudo_password(_sudo(1, "a password is required"))[0]


def test_nightly_audit_runs_the_sudo_check(nightly, monkeypatch):
    monkeypatch.setattr(nightly, "check_toolcache", lambda repos, token: [], raising=False)
    monkeypatch.setattr(nightly, "check_sudo_password", lambda: ["sudo runs without a password again (test)"])
    findings, count, _, _ = nightly.audit(False, TOKEN)
    assert "sudo runs without a password again (test)" in findings and count >= 1


SUDO_IMAGE = "ghcr.io/catthehacker/ubuntu:act-24.04"


@pytest.mark.skipif(not (shutil.which("docker") and subprocess.run(
    ["docker", "image", "inspect", SUDO_IMAGE], capture_output=True).returncode == 0), reason=f"needs {SUDO_IMAGE}")
def test_sudo_check_against_real_sudo_as_bill():
    """The real interface: sudo 1.9 in a throwaway box, as bill, NOPASSWD then PASSWD, its real message."""
    import secrets
    box = "q130-box-" + secrets.token_hex(4)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", box, "--entrypoint", "sleep", SUDO_IMAGE, "300"],
                   check=True, capture_output=True)
    try:
        def root(cmd):
            return subprocess.run(["docker", "exec", box, "sh", "-c", cmd], capture_output=True, text=True, check=True)

        root("/usr/sbin/useradd -m -s /bin/bash bill && echo 'bill:Unix-pw-1' | /usr/sbin/chpasswd && "
             "grep -rlE 'NOPASSWD' /etc/sudoers /etc/sudoers.d | xargs -r sed -i 's/NOPASSWD://' && "
             "printf 'bill ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/90-bill && chmod 0440 /etc/sudoers.d/90-bill "
             "&& mkdir -p /opt/q130 /home/bill/.local/state/quality-framework/qfx3 && "
             "echo '{\"applied\": 1766150000.0}' > /home/bill/.local/state/quality-framework/qfx3/journal.json && "
             "chown -R bill:bill /home/bill/.local")
        subprocess.run(["docker", "cp", str(ROOT / "scripts" / "qf_drift_audit.py"), f"{box}:/opt/q130/"], check=True)
        code = "import sys; sys.path.insert(0, '/opt/q130'); import qf_drift_audit as d; print(d.check_sudo_password())"

        def check():
            out = subprocess.run(["docker", "exec", "-u", "bill", "-e", "HOME=/home/bill", box, "python3", "-c", code],
                                 capture_output=True, text=True, stdin=subprocess.DEVNULL)
            assert out.returncode == 0, out.stderr
            return out.stdout.strip()

        assert "sudo runs without a password again" in check(), "NOPASSWD: the nightly check alerts"
        root("printf 'bill ALL=(ALL) PASSWD: ALL\\n' > /etc/sudoers.d/90-bill && visudo -c")
        assert check() == "[]", "PASSWD: sudo's real message is 'a password is required', so no finding"
    finally:
        subprocess.run(["docker", "rm", "-f", box], capture_output=True)
