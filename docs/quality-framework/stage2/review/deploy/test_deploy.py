"""Offline lint checks for the stage 2 review deployment templates."""

import configparser
import json
from pathlib import Path
import re
import shlex
import subprocess
import tomllib

import pytest
import yaml


DEPLOY = Path(__file__).resolve().parent
SOCKET_HOST = "/var/lib/ci-qfgate/qf-review/heretic.sock"
HOST_DIR = str(Path(SOCKET_HOST).parent)
JOB_DIR = "/run/qf-review"
# FQDN switch (12-18): the host's public CA bundle, one file, read-only, so jobs trust https://gitea.home.arpa.
CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
JOB_LEDGER = f"{JOB_DIR}/review-quota.jsonl"
REVIEW_JOBS = ("adversarial", "design")


@pytest.fixture
def workflow():
    return yaml.safe_load((DEPLOY / "qf-review.yml").read_text(encoding="utf-8"))


@pytest.fixture
def bridge():
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str
    with (DEPLOY / "qf-review-bridge.service").open(encoding="utf-8") as source:
        unit.read_file(source)
    return unit


def run_steps(workflow):
    for job_name, job in workflow["jobs"].items():
        for index, step in enumerate(job["steps"], start=1):
            if "run" in step:
                yield f"{job_name} step {index}", step["run"]


@pytest.fixture
def runner():
    return yaml.safe_load((DEPLOY / "runner-config.yaml").read_text(encoding="utf-8"))


def test_workflow_trigger(workflow):
    assert isinstance(workflow, dict), "Workflow YAML must parse as a mapping"
    assert workflow.get("on", workflow.get(True)) == ["pull_request"], (
        "Workflow must trigger only on pull_request"
    )


def test_superseded_runs_are_cancelled(workflow):
    # WHY (q109): a new push to a PR cancels that PR's older run, queued or running, so the single qf-review runner
    # never spends 11-13 min per job on heads nobody will merge (12-15: ~9 superseded heads queued ahead of 3 live).
    # The group names the repository too, so the same PR number in two gated repos can't cancel each other.
    assert workflow.get("concurrency") == {
        "group": "qf-review-${{ gitea.repository }}-${{ gitea.event.pull_request.number }}",
        "cancel-in-progress": True,
    }
    for name, job in workflow["jobs"].items():
        assert "concurrency" not in job, f"{name}: one workflow-level group, no per-job groups"


def test_review_jobs(workflow):
    jobs = workflow["jobs"]
    assert set(jobs) == {"adversarial", "design"}, "Expected exactly the adversarial and design jobs"
    for name, job in jobs.items():
        assert job.get("runs-on") == "qf-review", f"{name} must run on qf-review"
        assert job.get("timeout-minutes") == 50, f"{name} must have a 50-minute timeout"


def test_run_steps_do_not_interpolate_expressions(workflow):
    for step, script in run_steps(workflow):
        assert "${{" not in script, f"{step} must pass Gitea expressions through env"


def test_run_steps_have_valid_shell_syntax(workflow):
    if not Path("/bin/sh").is_file():
        pytest.skip("/bin/sh is unavailable")
    for step, script in run_steps(workflow):
        result = subprocess.run(
            ["/bin/sh", "-n"], input=script, text=True, capture_output=True, check=False
        )
        assert result.returncode == 0, f"{step} failed sh -n: {result.stderr.strip()}"


def test_judge_is_archived_from_base(workflow):
    archive = 'git archive "$BASE_SHA" .quality/review .quality/review.toml'
    for name, job in workflow["jobs"].items():
        assert archive in job["steps"][0].get("run", ""), f"{name} must archive its judge from BASE_SHA"
    for step, script in run_steps(workflow):
        for forbidden in ("git checkout", "pip", "uv ", "npm", "./src", "src/"):
            assert forbidden not in script, f"{step} contains forbidden shell text {forbidden!r}"


def test_gitea_token_is_confined_to_fetch_env(workflow):
    allowed_count = 0
    for name, job in workflow["jobs"].items():
        fetch_env = job["steps"][0].get("env", {})
        token_count = sum(str(value).count("gitea.token") for value in fetch_env.values())
        assert token_count, f"{name} fetch step must receive gitea.token through env"
        allowed_count += token_count
        for index, step in enumerate(job["steps"][1:], start=2):
            assert "gitea.token" not in str(step.get("env", {})), (
                f"{name} step {index} env must not receive gitea.token"
            )
    assert str(workflow).count("gitea.token") == allowed_count, (
        "gitea.token must appear only in the first step's env in each job"
    )


@pytest.mark.parametrize("job", REVIEW_JOBS)
def test_fetch_checks_for_base_judge(workflow, job):
    archive = 'git archive "$BASE_SHA" .quality/review .quality/review.toml | tar -x -C ../in'
    check = 'test -f ../in/.quality/review/review.py || { echo "ERROR qf-review: judge missing at base"; exit 2; }'
    lines = workflow["jobs"][job]["steps"][0]["run"].splitlines()
    assert lines.count(check) == 1
    assert lines.index(check) == lines.index(archive) + 1


def test_workflow_never_reaches_a_docker_daemon(workflow):
    # INVARIANT: the daemon socket never enters a job. A PR runs its own HEAD workflow on this runner, and the
    # daemon is shared with other repos' gate jobs, so the workflow must not use docker in any form.
    text = (DEPLOY / "qf-review.yml").read_text(encoding="utf-8")
    for forbidden in ("docker run", "docker.sock", "DOCKER_HOST"):
        assert forbidden not in text, f"qf-review.yml must not mention {forbidden!r}"
    for step, script in run_steps(workflow):
        assert not re.search(r"docker", script, re.IGNORECASE), f"{step} must not call docker"
    for name, job in workflow["jobs"].items():
        for index, step in enumerate(job["steps"], start=1):
            assert "docker" not in str(step.get("env", {})).lower(), f"{name} step {index} env mentions docker"


def test_workflow_adds_no_containers_or_volumes(workflow):
    for name, job in workflow["jobs"].items():
        for key in ("container", "services", "volumes"):
            assert key not in job, f"{name} must not declare {key}; mounts come only from the runner config"
        for index, step in enumerate(job["steps"], start=1):
            for key in ("container", "services", "volumes", "uses"):
                assert key not in step, f"{name} step {index} must not declare {key}"


def test_socket_path_matches_example_config(bridge):
    with (DEPLOY.parent / "review.example.toml").open("rb") as source:
        expected_socket = tomllib.load(source)["local"]["socket"]
    listener = re.search(r"\bUNIX-LISTEN:([^,\s]+),", bridge["Service"].get("ExecStart", ""))
    assert listener, "Bridge ExecStart must specify a UNIX-LISTEN socket path"
    host_socket = Path(listener[1])
    assert str(host_socket.parent) == bridge["Service"].get("ReadWritePaths") == HOST_DIR, (
        "Bridge socket must live in the mounted qf-review dir"
    )
    assert expected_socket == f"{JOB_DIR}/{host_socket.name}", (
        f"[local].socket must be the bridge socket as seen in the job ({JOB_DIR}/{host_socket.name})"
    )


def test_runner_config_mounts_only_the_review_dir(runner):
    container = runner["container"]
    assert container.get("valid_volumes") == [HOST_DIR, CA_BUNDLE], (
        "valid_volumes must be exactly the qf-review dir and the CA bundle file"
    )
    options = shlex.split(container.get("options", ""))
    assert options.count("-v") == 2 and not any(o.startswith(("--volume", "--mount")) for o in options), (
        "runner options must add exactly two -v mounts and no --volume/--mount"
    )
    mounts = [options[i + 1] for i, o in enumerate(options) if o == "-v"]
    assert mounts == [f"{HOST_DIR}:{JOB_DIR}", f"{CA_BUNDLE}:{CA_BUNDLE}:ro"], (
        f"the mounts must be {HOST_DIR}:{JOB_DIR} and the CA bundle read-only"
    )
    assert runner["runner"].get("envs") == {"NODE_EXTRA_CA_CERTS": CA_BUNDLE}, (
        "the only job env the runner adds is NODE_EXTRA_CA_CERTS pointing at the mounted bundle"
    )
    for forbidden in ("docker.sock", "DOCKER_HOST", "/run/ci-qfgate", "--privileged", "--cap-add", "--network"):
        assert forbidden not in container.get("options", ""), f"runner options must not contain {forbidden}"
    assert container.get("privileged") is False, "jobs must not be privileged"
    assert runner["runner"].get("labels") == ["qf-review:docker://local/mx-runner:25"], "one qf-review label"
    assert runner["runner"].get("capacity") == 1, "one job at a time"
    assert runner["cache"].get("enabled") is False, "no shared cache between jobs"


def test_runner_config_never_gives_jobs_the_daemon(runner):
    # Gitea runner docs say a concrete docker_host (or an empty one) is mounted into job containers; only "-" isn't.
    # A probe on 2026-12-11 found the daemon socket inside a qf-review job container. The runner gets the daemon
    # from DOCKER_HOST in its own container environment instead.
    assert runner["container"].get("docker_host") == "-", (
        'container.docker_host must be "-" so the runner does not mount the daemon socket into job containers'
    )


def test_runner_options_are_exactly_the_review_mount(runner):
    # An allowlist, not a denylist: any extra token could bind a parent dir of the daemon socket (`-v=/run:/x`),
    # switch to host networking or add privileges, and a denylist always misses a spelling (Codex review 12-11).
    tokens = shlex.split(runner["container"].get("options") or "")
    # QF f11: plus a per-job tmpfs over /opt/hostedtoolcache, so jobs never share the act-toolcache volume.
    # FQDN switch: plus the host CA bundle, the single file, read-only (never its directory).
    assert tokens == ["-v", f"{HOST_DIR}:{JOB_DIR}", "-v", f"{CA_BUNDLE}:{CA_BUNDLE}:ro",
                      "--tmpfs", "/opt/hostedtoolcache:exec"], (
        f"runner options must be exactly -v {HOST_DIR}:{JOB_DIR} -v {CA_BUNDLE}:{CA_BUNDLE}:ro"
        " --tmpfs /opt/hostedtoolcache:exec"
    )
    # container.network is a separate runner setting; host networking there would bypass the options check.
    assert runner["container"].get("network", "") in ("", None), "container.network must stay unset (no host network)"


def test_review_invocations(workflow):
    for name, job in workflow["jobs"].items():
        script = job["steps"][1]["run"].replace("\\\n", "")
        calls = list(re.finditer(r"\breview\.py\b", script))
        assert len(calls) == 1, f"{name} must invoke review.py exactly once, found {len(calls)}"
        call_arguments = re.split(r"[\n;|&]", script[calls[0].end():], maxsplit=1)[0]
        assert re.search(r"\bexec python3\s+-I\s+-B\s+in/\.quality/review/review\.py\b", script), (
            f"{name} must exec python3 -I -B in/.quality/review/review.py (the BASE judge)"
        )
        arguments = {
            "--gate": name,
            "--ledger": JOB_LEDGER,
            "--config": "in/.quality/review.toml",
            "--diff": "in/pr.diff",
            "--out": "in/result.json",
        }
        if name == "design":
            arguments["--doc"] = "in/design.md"
        for flag, value in arguments.items():
            pattern = rf"(?<!\S){re.escape(flag)}\s+{re.escape(value)}(?=\s|['\"]|$)"
            assert re.search(pattern, call_arguments), f"{name} review.py must pass {flag} {value}"


@pytest.mark.parametrize("job", REVIEW_JOBS)
def test_print_all_findings_step(workflow, job):
    step = workflow["jobs"][job]["steps"][-1]
    assert step["name"] == "print all findings"
    assert step.get("if") == "always()"
    assert "env" not in step
    for forbidden in ("docker", "token", "${{"):
        assert forbidden not in step["run"].lower()


@pytest.mark.parametrize("job", REVIEW_JOBS)
def test_print_all_findings_output(workflow, job, tmp_path):
    if not Path("/bin/sh").is_file():
        pytest.skip("/bin/sh is unavailable")
    step = workflow["jobs"][job]["steps"][-1]
    assert step["name"] == "print all findings"
    command = ["/bin/sh", "-c", step["run"]]

    missing = subprocess.run(command, cwd=tmp_path, text=True, capture_output=True, check=False)
    assert missing.returncode == 0, missing.stderr
    assert "no review result" in missing.stdout

    sample = {
        "findings": [{"severity": "high", "file": "example.py", "line": 4, "issue": "Missing input check"}],
        "experts": [{"role": "security", "checked": True, "note": "Reviewed input handling"}],
    }
    if job == "design":
        sample["sections"] = [{"name": "Alternatives", "answered": False, "note": "Needs a comparison"}]
    result_path = tmp_path / "in" / "result.json"
    result_path.parent.mkdir()
    result_path.write_text(json.dumps(sample), encoding="utf-8")

    present = subprocess.run(command, cwd=tmp_path, text=True, capture_output=True, check=False)
    assert present.returncode == 0, present.stderr
    assert "finding 'high' 'example.py':4: 'Missing input check'" in present.stdout
    assert "expert 'security' checked=True: 'Reviewed input handling'" in present.stdout
    if job == "design":
        assert "section 'Alternatives' answered=False: 'Needs a comparison'" in present.stdout


@pytest.mark.parametrize("job", REVIEW_JOBS)
def test_print_all_findings_resists_log_command_injection(workflow, job, tmp_path):
    # The findings are model output steered by the PR diff. A log line that STARTS with "::" is a runner
    # workflow command (::add-mask::, ::error::, ::stop-commands::), so no printed line may start with it.
    if not Path("/bin/sh").is_file():
        pytest.skip("/bin/sh is unavailable")
    step = workflow["jobs"][job]["steps"][-1]
    hostile = "x\n::error::pwned\n::add-mask::secret\r::stop-commands::t ::warning::w\x85::notice::n"
    sample = {
        "findings": [{"severity": "::error::sev\n::x::", "file": "::f.py\n::error::file", "line": 1,
                      "issue": hostile}],
        "experts": [{"role": "::error::role", "checked": True, "note": hostile}],
    }
    if job == "design":
        sample["sections"] = [{"name": "::error::name", "answered": False, "note": hostile}]
    result_path = tmp_path / "in" / "result.json"
    result_path.parent.mkdir()
    result_path.write_text(json.dumps(sample), encoding="utf-8")
    out = subprocess.run(["/bin/sh", "-c", step["run"]], cwd=tmp_path, text=True, capture_output=True,
                         check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    assert lines, "the print step printed nothing"
    for line in lines:
        assert not line.lstrip().startswith("::"), f"line starts a workflow command: {line!r}"
        assert line.startswith(("finding ", "expert ", "section ")), f"line lacks a fixed prefix: {line!r}"
    assert len(lines) == len(sample["findings"]) + len(sample["experts"]) + len(sample.get("sections", []))


def test_design_passes_when_document_is_unchanged(workflow):
    fetch, review = workflow["jobs"]["design"]["steps"][:2]
    assert re.search(
        r"git diff --quiet [^\n]* -- docs/design\.md; then\s+touch \.\./in/unchanged\b",
        fetch["run"],
    ), "Design fetch must write the unchanged marker when docs/design.md has no diff"
    assert re.search(
        r'if \[ -e in/unchanged \]; then\s+echo "PASS qf-review/design:[^"\n]*";\s+exit 0\b',
        review["run"],
    ), "Design review must print PASS qf-review/design: and exit 0 when the marker exists"


def test_bridge_system_unit(bridge):
    service = bridge["Service"]
    start = service.get("ExecStart", "")
    assert start.startswith("/usr/bin/socat "), "Bridge ExecStart must launch /usr/bin/socat"
    for argument in (f"UNIX-LISTEN:{SOCKET_HOST},", "mode=0600", "fork", "max-children=2"):
        assert argument in start, f"Bridge ExecStart is missing {argument}"
    assert start.endswith(" TCP:127.0.0.1:8090"), "Bridge must forward to TCP:127.0.0.1:8090"
    assert service.get("ExecStartPre") == f"/bin/rm -f {SOCKET_HOST}", (
        "Bridge ExecStartPre must remove the stale socket"
    )
    assert service.get("Restart") == "always", "Bridge Restart must be always"
    assert bridge["Install"].get("WantedBy") == "multi-user.target", (
        "Bridge is a system unit and must be installed under multi-user.target"
    )
    # Runs as the gate's rootless-docker user, so the job's container root (mapped to it) can open the socket.
    assert service.get("User") == "ci-qfgate" and service.get("Group") == "ci-qfgate", (
        "Bridge must run as ci-qfgate:ci-qfgate"
    )
    hardening = {
        "NoNewPrivileges": "yes",
        "ProtectSystem": "strict",
        "ReadWritePaths": str(Path(SOCKET_HOST).parent),
        "ProtectHome": "yes",
        "PrivateTmp": "yes",
        "RestrictAddressFamilies": "AF_UNIX AF_INET",
        "IPAddressDeny": "any",
        "IPAddressAllow": "localhost",
        "UMask": "0077",
    }
    for key, value in hardening.items():
        assert service.get(key) == value, f"Bridge must set {key}={value}"

