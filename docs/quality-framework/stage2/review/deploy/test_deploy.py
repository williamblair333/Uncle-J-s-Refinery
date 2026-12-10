"""Offline lint checks for the stage 2 review deployment templates."""

import configparser
from pathlib import Path
import re
import shlex
import subprocess
import tomllib

import pytest
import yaml


DEPLOY = Path(__file__).resolve().parent
SOCKET_HOST = "/var/lib/ci-qfgate/qf-review/heretic.sock"
SOCKET_MOUNT = f"{SOCKET_HOST}:/run/qf-review/heretic.sock"
LEDGER_MOUNT = "/var/lib/ci-qfgate/qf-review/review-quota.jsonl:/ledger.jsonl"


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
def docker_runs(workflow):
    commands = []
    for step, script in run_steps(workflow):
        for line in script.replace("\\\n", "").splitlines():
            match = re.search(r"\bdocker\s+run\b.*", line)
            if match:
                commands.append((step, match[0]))
    assert commands, "Workflow must contain docker run commands"
    return commands


def mounts(command):
    return re.findall(r"(?:^|\s)-v\s+(\S+)", command)


def test_workflow_trigger(workflow):
    assert isinstance(workflow, dict), "Workflow YAML must parse as a mapping"
    assert workflow.get("on", workflow.get(True)) == ["pull_request"], (
        "Workflow must trigger only on pull_request"
    )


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


def test_docker_run_is_hardened(docker_runs):
    required = (
        "--network none", "--read-only", "--cap-drop ALL",
        "--security-opt no-new-privileges", "--pull never", "--rm",
    )
    forbidden = ("--privileged", "docker.sock", "--network host", "--cap-add", "--user")
    for step, command in docker_runs:
        options = shlex.split(command.partition(" sh -c ")[0])
        for flag in required:
            words = flag.split()
            assert any(options[i:i + len(words)] == words for i in range(len(options))), (
                f"{step} docker run is missing {flag}"
            )
        for flag in forbidden:
            assert flag not in command, f"{step} docker run contains forbidden {flag}"
        volumes = mounts(command)
        assert len(volumes) == 2 and set(volumes) == {SOCKET_MOUNT, LEDGER_MOUNT}, (
            f"{step} docker run must mount exactly the review socket and ledger, got {volumes}"
        )


def test_socket_mount_target_matches_example_config(docker_runs):
    with (DEPLOY.parent / "review.example.toml").open("rb") as source:
        expected_socket = tomllib.load(source)["local"]["socket"]
    for step, command in docker_runs:
        targets = [volume.split(":", 1)[1] for volume in mounts(command)
                   if volume.startswith(f"{SOCKET_HOST}:")]
        assert targets == [expected_socket], (
            f"{step} socket mount target must match [local].socket ({expected_socket})"
        )


def test_review_invocations(workflow):
    for name, job in workflow["jobs"].items():
        scripts = "\n".join(step.get("run", "") for step in job["steps"]).replace("\\\n", "")
        calls = list(re.finditer(r"\breview\.py\b", scripts))
        assert len(calls) == 1, f"{name} must invoke review.py exactly once, found {len(calls)}"
        call_arguments = re.split(r"[\n;|&]", scripts[calls[0].end():], maxsplit=1)[0]
        assert re.search(r"\bpython3\s+-I\s+-B\s+\S*\breview\.py\b", scripts), (
            f"{name} must run review.py with python3 -I -B"
        )
        arguments = {
            "--gate": name,
            "--ledger": "/ledger.jsonl",
            "--config": "/in/.quality/review.toml",
        }
        if name == "design":
            arguments["--doc"] = "/in/design.md"
        for flag, value in arguments.items():
            pattern = rf"(?<!\S){re.escape(flag)}\s+{re.escape(value)}(?=\s|['\"]|$)"
            assert re.search(pattern, call_arguments), f"{name} review.py must pass {flag} {value}"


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


def test_bridge_and_mount_host_paths_agree(bridge, docker_runs):
    listener = re.search(r"\bUNIX-LISTEN:([^,\s]+),", bridge["Service"].get("ExecStart", ""))
    assert listener, "Bridge ExecStart must specify a UNIX-LISTEN socket path"
    socket_host = listener[1]
    for step, command in docker_runs:
        host_by_target = {
            target: host for host, _, target in (volume.partition(":") for volume in mounts(command))
        }
        assert host_by_target.get("/run/qf-review/heretic.sock") == socket_host, (
            f"{step} socket mount host path must match the bridge listener {socket_host}"
        )
        ledger_host = host_by_target.get("/ledger.jsonl")
        assert ledger_host and Path(ledger_host).parent == Path(socket_host).parent, (
            f"{step} ledger and bridge socket must share a host directory"
        )
