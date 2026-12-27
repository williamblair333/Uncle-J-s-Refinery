"""Offline lint checks for the stage 3 figure evidence gate deployment templates."""

import configparser
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess

import pytest
import yaml


DEPLOY = Path(__file__).resolve().parent
SOCKET_HOST = "/var/lib/ci-qfgate/qf-figure/gitea.sock"
HOST_DIR = str(Path(SOCKET_HOST).parent)
JOB_DIR = "/run/qf-figure"


@pytest.fixture
def workflow():
    return yaml.safe_load((DEPLOY / "qf-figure.yml").read_text(encoding="utf-8"))


@pytest.fixture
def bridge():
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str
    with (DEPLOY / "qf-figure-bridge.service").open(encoding="utf-8") as source:
        unit.read_file(source)
    return unit


@pytest.fixture
def runner():
    return yaml.safe_load((DEPLOY / "runner-config.yaml").read_text(encoding="utf-8"))


def run_steps(workflow):
    for job_name, job in workflow["jobs"].items():
        for index, step in enumerate(job["steps"], start=1):
            if "run" in step:
                yield f"{job_name} step {index} ({step.get('name', '')})", step["run"]


def test_workflow_trigger_and_runner(workflow):
    assert isinstance(workflow, dict), "Workflow YAML must parse as a mapping"
    assert workflow.get("on", workflow.get(True)) == ["pull_request"], (
        "Workflow must trigger only on pull_request"
    )
    jobs = workflow["jobs"]
    assert set(jobs) == {"figure"}, "Expected a single figure job"
    assert jobs["figure"].get("runs-on") == "qf-figure"


def test_run_steps_do_not_interpolate_expressions(workflow):
    for step, script in run_steps(workflow):
        assert "${{" not in script, f"{step} must pass Gitea expressions through env"


def test_run_steps_have_valid_bash_syntax(workflow):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    for step, script in run_steps(workflow):
        result = subprocess.run(
            ["/bin/bash", "-n"], input=script, text=True, capture_output=True, check=False
        )
        assert result.returncode == 0, f"{step} failed bash -n: {result.stderr.strip()}"


def test_gitea_token_is_confined_to_fetch_env(workflow):
    steps = workflow["jobs"]["figure"]["steps"]
    fetch_steps = [s for s in steps if s.get("name") == "fetch"]
    assert len(fetch_steps) == 1
    fetch_step = fetch_steps[0]
    fetch_env = fetch_step.get("env", {})
    token_count = sum(str(v).count("gitea.token") for v in fetch_env.values())
    assert token_count == 1, "fetch step must receive gitea.token exactly once in env"
    for step in steps:
        if step is not fetch_step:
            assert "gitea.token" not in str(step.get("env", {})), (
                f"step {step.get('name')} env must not receive gitea.token"
            )
            assert "TOKEN" not in step.get("env", {}), (
                f"step {step.get('name')} env must not define TOKEN"
            )
    assert str(workflow).count("gitea.token") == 1, "gitea.token must appear only in fetch env"


def test_job_token_is_sent_only_to_the_figure_repo(workflow):
    # The token belongs to the figure repo. Refinery is public on this Gitea and is fetched without it.
    fetch = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")["run"]
    lines = [line for line in fetch.splitlines() if "fetch" in line and "git" in line]
    header_lines = [line for line in lines if "extraHeader" in line]
    assert len(header_lines) == 1 and "/$REPO.git" in header_lines[0]
    refinery = [line for line in lines if "Uncle-J-s-Refinery" in line]
    assert refinery and all("extraHeader" not in line for line in refinery)


def test_workflow_never_references_docker_or_ci_qfgate(workflow):
    text = (DEPLOY / "qf-figure.yml").read_text(encoding="utf-8")
    for forbidden in ("docker", "docker.sock", "DOCKER_HOST", "ci-qfgate"):
        assert forbidden.lower() not in text.lower(), f"qf-figure.yml must not mention {forbidden!r}"


def test_workflow_adds_no_containers_services_or_volumes(workflow):
    for name, job in workflow["jobs"].items():
        for key in ("container", "services", "volumes"):
            assert key not in job, f"{name} must not declare {key}"
        for index, step in enumerate(job["steps"], start=1):
            for key in ("container", "services", "volumes", "uses"):
                assert key not in step, f"{name} step {index} must not declare {key}"


def test_runner_config_isolation(runner):
    container = runner["container"]
    assert container.get("valid_volumes") == [HOST_DIR], (
        "valid_volumes must be exactly the qf-figure dir"
    )
    options = shlex.split(container.get("options", ""))
    # QF f11: plus a per-job tmpfs over /opt/hostedtoolcache, so jobs never share the act-toolcache volume.
    assert options == ["-v", f"{HOST_DIR}:{JOB_DIR}:ro", "--tmpfs", "/opt/hostedtoolcache:exec"], (
        f"runner options must be exactly -v {HOST_DIR}:{JOB_DIR}:ro --tmpfs /opt/hostedtoolcache:exec"
    )
    # The runner ignores --network inside options, so only this setting takes the network away.
    assert container.get("network") == "none", "container.network must be none"
    assert container.get("privileged") is False
    assert container.get("force_pull") is False
    assert container.get("docker_host") == "-"
    assert runner["runner"].get("labels") == ["qf-figure:docker://local/qf-figure:1"]
    assert runner["runner"].get("capacity") == 1
    assert runner["runner"].get("timeout") == "1h"
    assert runner["cache"].get("enabled") is False


def test_bridge_system_unit(bridge):
    service = bridge["Service"]
    start = service.get("ExecStart", "")
    assert start.startswith("/usr/bin/socat "), "Bridge ExecStart must launch /usr/bin/socat"
    for argument in (f"UNIX-LISTEN:{SOCKET_HOST},", "mode=0600", "fork", "max-children=2"):
        assert argument in start, f"Bridge ExecStart is missing {argument}"
    assert start.endswith(" TCP:127.0.0.1:3000"), "Bridge must forward only to TCP:127.0.0.1:3000"
    assert service.get("ExecStartPre") == f"/bin/rm -f {SOCKET_HOST}"
    assert service.get("Restart") == "always"
    assert bridge["Install"].get("WantedBy") == "multi-user.target"
    assert service.get("User") == "ci-qfgate" and service.get("Group") == "ci-qfgate"
    hardening = {
        "NoNewPrivileges": "yes",
        "ProtectSystem": "strict",
        "ReadWritePaths": HOST_DIR,
        "ProtectHome": "yes",
        "PrivateTmp": "yes",
        "RestrictAddressFamilies": "AF_UNIX AF_INET",
        "IPAddressDeny": "any",
        "IPAddressAllow": "localhost",
        "UMask": "0077",
    }
    for key, value in hardening.items():
        assert service.get(key) == value, f"Bridge must set {key}={value}"


def test_bridge_socket_name_matches_workflow(bridge, workflow):
    listener = re.search(r"\bUNIX-LISTEN:([^,\s]+),", bridge["Service"].get("ExecStart", ""))
    assert listener, "Bridge ExecStart must specify a UNIX-LISTEN socket path"
    host_socket = Path(listener[1])
    assert str(host_socket.parent) == HOST_DIR
    bridge_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "bridge")
    connect = re.search(r"\bUNIX-CONNECT:([^\s]+)", bridge_step["run"])
    assert connect, "Workflow bridge step must connect to a unix socket"
    assert connect[1] == f"{JOB_DIR}/{host_socket.name}"


def non_comment_lines(script: str) -> str:
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


@pytest.mark.parametrize("cards,ok", [
    (["lo"], True), (["eth0", "lo"], False), (["lo", "veth0"], False), (["lo", ".eth0"], False), (["eth0"], False), ([], False),
])
def test_first_step_fails_when_the_job_has_a_network(workflow, tmp_path, cards, ok):
    step = workflow["jobs"]["figure"]["steps"][0]
    assert set(step) == {"name", "run"} and step["name"] == "no-network", "nothing may skip or soften this step"
    assert step["run"].count("/proc/net/dev") == 1
    dev = tmp_path / "dev"
    dev.write_text("Inter-|   Receive                |  Transmit\n face |bytes    packets errs|bytes    packets errs\n"
                   + "".join(f"{card:>6}: 1296 16 0 1296 16 0\n" for card in cards))
    result = subprocess.run(["bash", "-c", step["run"].replace("/proc/net/dev", str(dev))], capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stdout + result.stderr
    assert ok or "must have no network card but lo" in result.stdout


def test_bridge_checks_http_version(workflow):
    bridge_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "bridge")
    )
    assert "curl " in bridge_code
    assert "http://127.0.0.1:3000/api/v1/version" in bridge_code
    assert "qf-version.json" in bridge_code
    assert "-w" in bridge_code
    assert "200" in bridge_code


def test_judge_comes_from_refinery_main_and_base_sha(workflow):
    fetch_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")
    )
    assert "--depth" not in fetch_code
    assert "merge-base --is-ancestor" in fetch_code
    assert '"$GATE_COMMIT"' in fetch_code and 'archive "$GATE_COMMIT"' in fetch_code
    assert "archive FETCH_HEAD" not in fetch_code
    assert "sha256sum -c" in fetch_code
    assert "http://127.0.0.1:3000/bill/Uncle-J-s-Refinery.git" in fetch_code
    assert "docs/quality-framework/gates/evidence_gate.py" in fetch_code
    assert 'git archive "$BASE_SHA" scripts/check-figure.py scripts/check_figure_fc.py' in fetch_code
    assert 'git archive "$HEAD_SHA"' not in fetch_code
    assert "chown -R root:root ../judge" in fetch_code
    assert "chmod -R a-w ../judge" in fetch_code
    build_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    )
    assert "mapfile -t" in build_code
    assert "runuser -u builder -- env -i" in build_code
    assert "python3 -E -s ../judge/check-figure.py" in build_code
    assert "python3 -I ../judge/evidence_gate.py" in build_code
    assert '--manifest "../manifests/$name.toml"' in build_code
    assert "scripts/check-figure.py" not in build_code


def _fetch_step(workflow):
    return next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")


def test_gate_pin_matches_a_real_refinery_commit(workflow):
    env = _fetch_step(workflow)["env"]
    commit, digest = env["GATE_COMMIT"], env["GATE_SHA256"]
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=DEPLOY, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        pytest.skip("git is unavailable")
    if top.returncode != 0:
        pytest.skip("test file is not inside a git checkout; cannot verify the gate pin")
    repo = top.stdout.strip()

    def git(*args):
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=False)

    assert git("cat-file", "-e", f"{commit}^{{commit}}").returncode == 0, "pinned commit object missing"
    assert git("merge-base", "--is-ancestor", commit, "HEAD").returncode == 0, "pin is not an ancestor of HEAD"
    blob = git("show", f"{commit}:docs/quality-framework/gates/evidence_gate.py")
    assert blob.returncode == 0, "evidence_gate.py missing at the pinned commit"
    assert hashlib.sha256(blob.stdout).hexdigest() == digest


def test_build_uses_base_scripts_and_justfile(workflow):
    step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    assert "BASE_SHA" in step["env"]
    code = non_comment_lines(step["run"])
    rm_idx = code.index("rm -rf scripts justfile")
    archive_idx = code.index('git archive "$BASE_SHA" justfile scripts')
    assert "ERROR qf-figure: BASE scripts/justfile missing" in code
    assert rm_idx < archive_idx < code.index("node scripts/export-solids.mjs")
    assert archive_idx < code.index("mv .git ../src.git")
    assert "run from BASE" in step["run"] or "run from BASE" in (DEPLOY / "qf-figure.yml").read_text(encoding="utf-8")


def test_gate_call_passes_tracked_numerals(workflow):
    code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    )
    assert '--tracked-numerals "../manifests/$name.numerals.json"' in code


def _init_git_repo(src: Path) -> None:
    src.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=src, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=src, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=src, check=True)


def test_invention_marked_figures_fail_the_tripwire(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)

    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    (src / "figures" / "fig2").mkdir(parents=True)
    (src / "figures" / "fig2" / "SOURCE.md").write_text("---\ninvention: yes\n---\n", encoding="utf-8")
    (src / "figures" / "fig3").mkdir(parents=True)
    (src / "figures" / "fig3" / "SOURCE.md").write_text(
        "---\ninvention: no\n---\n\ninvention: yes\n", encoding="utf-8"
    )
    (src / "figures" / "fig4").mkdir(parents=True)
    (src / "figures" / "fig4" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "figures" / "fig1" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    (src / "figures" / "fig2" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    (src / "figures" / "fig3" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    # Flipping fig4 to invention: yes in HEAD must not dodge the gate (BASE says no).
    (src / "figures" / "fig4" / "SOURCE.md").write_text("---\ninvention: yes\n---\n", encoding="utf-8")
    # New invention figure in HEAD must be skipped.
    (src / "figures" / "fig5").mkdir(parents=True)
    (src / "figures" / "fig5" / "SOURCE.md").write_text("---\ninvention: yes\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    # Tripwire (3.5): fig2, fig4 and fig5 are marked at HEAD under figures/, so the whole PR fails.
    # fig3 only mentions it in the body, which doesn't count. Names are never printed.
    assert result.returncode != 0
    assert "FAIL qf-figure: 3 figure(s) under figures/ marked invention: yes" in result.stderr
    for name in ("fig2", "fig4", "fig5"):
        assert name not in result.stdout + result.stderr
    assert not (tmp_path / "figures.list").exists()


def _commit(src: Path, files: dict, message: str) -> str:
    for name, text in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=src, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()


@pytest.mark.parametrize(
    "base_list, head_list, inventions, fails",
    [
        ("mirror", None, True, True),
        (None, "mirror", True, True),
        ("mirror", "mirror", True, True),
        (None, None, True, False),
        ("comments", "comments", True, False),
        ("mirror", "mirror", False, False),
    ],
)
def test_mirror_backstop(workflow, tmp_path, base_list, head_list, inventions, fails):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    listing = ".quality/mirrors.txt"
    comments = "# ignored\n  \n  # ignored too\n"
    contents = {"comments": comments, "mirror": comments + "push-marker\n"}
    marker = "private-marker.txt"
    files = {"README.md": "base"}
    if inventions:
        files[f"inventions/nested/{marker}"] = "fixture"
    if base_list:
        files[listing] = contents[base_list]
    base_sha = _commit(src, files, "base")
    files = {"README.md": "head"}
    if head_list:
        files[listing] = contents[head_list]
    elif base_list:
        (src / listing).unlink()
    head_sha = _commit(src, files, "head")
    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    output = result.stdout + result.stderr
    assert marker not in output and "nested" not in output and "push-marker" not in output
    if fails:
        assert result.returncode != 0
        assert output.splitlines() == [
            "FAIL qf-figure: inventions/ present while .quality/mirrors.txt lists a push mirror;"
            " remove the mirror first (names not printed)"
        ]
    else:
        assert result.returncode == 0, output
        assert "FAIL" not in output


def test_tripwire_fails_an_unchanged_marked_figure(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    base_sha = _commit(src, {"figures/fig1/SOURCE.md": "---\ninvention: no\n---\n",
                             "figures/secret/SOURCE.md": "---\ninvention: \"YES\"  # filed here by mistake\n---\n"},
                       "base")
    head_sha = _commit(src, {"figures/fig1/build.mjs": "// changed\n"}, "head")  # secret not touched
    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode != 0
    assert "FAIL qf-figure: 1 figure(s) under figures/ marked invention: yes" in result.stderr
    assert "secret" not in result.stdout + result.stderr


def test_tripwire_passes_once_the_figure_moves_to_inventions(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    base_sha = _commit(src, {"figures/fig1/SOURCE.md": "---\ninvention: no\n---\n",
                             "figures/fig3/SOURCE.md": "---\ninvention: no\n---\n\ninvention: yes\n",
                             "figures/secret/SOURCE.md": "---\ninvention: yes\n---\n"}, "base")
    (src / "inventions").mkdir()
    subprocess.run(["git", "mv", "figures/secret", "inventions/secret"], cwd=src, check=True)
    head_sha = _commit(src, {"figures/fig1/build.mjs": "// changed\n", "figures/fig3/build.mjs": "// changed\n"},
                       "move the invention figure out of figures/")
    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1", "fig3"]


def test_invalid_figure_name_is_rejected(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "figures" / "bad name").mkdir(parents=True)
    (src / "figures" / "bad name" / "build.mjs").write_text("// bad\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    result = subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert "invalid figure name" in result.stderr


@pytest.mark.parametrize("trigger_file", ["justfile", "package.json", "scripts/helper.py", ".gitea/workflows/qf-figure.yml"])
def test_rebuild_all_triggers(workflow, tmp_path, trigger_file):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    (src / "figures" / "fig2").mkdir(parents=True)
    (src / "figures" / "fig2" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    target = src / trigger_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    result = subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1", "fig2"]


def _build_check_code(workflow) -> str:
    return non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    )


def test_build_check_users_and_distinct_homes(workflow):
    build_code = _build_check_code(workflow)
    builder_m = re.search(
        r"runuser -u builder -- env -i \\\n\s*HOME=(\S+) .*?node scripts/export-solids.mjs",
        build_code,
        re.DOTALL,
    )
    checker_m = re.search(
        r"runuser -u checker -- env -i \\\n\s*HOME=(\S+) .*?check-figure\.py",
        build_code,
        re.DOTALL,
    )
    gate_code = build_code[build_code.rindex("runuser -u qfgate"):]
    qfgate_m = re.search(
        r"runuser -u qfgate -- env -i \\\n\s*HOME=(\S+) .*?evidence_gate\.py",
        gate_code,
        re.DOTALL,
    )
    assert builder_m, "builds must run as builder with env -i and HOME"
    assert checker_m, "check-figure.py must run as checker with env -i and HOME"
    assert qfgate_m, "evidence_gate.py must run as qfgate with env -i and HOME"
    homes = {builder_m.group(1), checker_m.group(1), qfgate_m.group(1)}
    assert len(homes) == 3, f"builder, checker, and qfgate HOME values must differ: {homes}"
    assert build_code.count("check-figure.py") == 1


def test_build_check_phase_ordering(workflow):
    build_code = _build_check_code(workflow)
    build_idx = build_code.index("node scripts/export-solids.mjs")
    build_done_idx = build_code.index("done", build_idx)
    pkill_idx = build_code.index("pkill -KILL -u builder")
    # Trailing newline: "chown -R root:root ." alone also matches the earlier "../manifests" lines.
    chown_idx = build_code.index("chown -R root:root .\n")
    chmod_idx = build_code.index("chmod -R a-w .\n")
    check_idx = build_code.index("check-figure.py")
    builder_ps_idx = build_code.index("ps -L -u builder -U builder -o pid=,lwp=,stat=,comm=")
    builder_real_kill_idx = build_code.index("pkill -KILL -U builder")
    assert build_done_idx < pkill_idx < builder_real_kill_idx < builder_ps_idx
    phase_b = build_code.index("runuser -u qfgate")
    assert builder_ps_idx < build_code.index("python3 -I - ") < phase_b
    assert phase_b < build_code.index("pkill -KILL -u qfgate") < build_code.index("ps -L -u qfgate")
    assert build_code.index("ps -L -u qfgate") < chown_idx < chmod_idx < check_idx
    checker_kill_idx = build_code.index("pkill -KILL -u checker")
    checker_ps_idx = build_code.index("ps -L -u checker -U checker -o pid=,lwp=,stat=,comm=")
    checker_real_kill_idx = build_code.index("pkill -KILL -U checker")
    assert check_idx < checker_kill_idx < checker_real_kill_idx < checker_ps_idx
    assert checker_ps_idx < build_code.index("evidence_gate.py")


def _survivor_check(build_code, user):
    if user == "qfgate":
        build_code = re.sub("^  ", "", build_code, flags=re.MULTILINE)
    match = re.search(
        rf'^for [^\n]*; do\n  rc=0\n  pkill -KILL -u {user} .*?'
        rf'\ndone\n[^\n]*\nif [^\n]*\n.*?'
        rf'FAIL qf-figure: {user} processes survived"\n  exit 2\nfi$',
        build_code,
        re.MULTILINE | re.DOTALL,
    )
    assert match, f"Missing {user} survivor check"
    return match.group()


def test_build_check_kills_builder_and_checker_processes(workflow):
    build_code = _build_check_code(workflow)
    for user in ("builder", "checker"):
        pkill_cmd = f"pkill -KILL -u {user}"
        loop = _survivor_check(build_code, user)
        assert pkill_cmd in loop
        assert f"pkill -KILL -U {user}" in loop
        assert f'echo "FAIL qf-figure: {user} processes survived"\n  exit 2' in (
            loop
        )
        # Once a user's processes are killed, nothing may start as that user again.
        assert f"runuser -u {user}" not in build_code[build_code.index(pkill_cmd) :]


def test_build_check_process_selections_use_both_uids(workflow):
    build_code = _build_check_code(workflow)
    kills = re.findall(r"^\s*pkill\s+([^\n]+)", build_code, re.MULTILINE)
    selections = re.findall(r"^\s*ps -L\s+([^\n]+)", build_code, re.MULTILINE)
    assert sorted(kills) == sorted(
        f"-KILL {flag} {user} || rc=$?"
        for user in ("builder", "qfgate", "checker")
        for flag in ("-u", "-U")
    )
    assert [selection.split()[:4] for selection in selections] == [
        ["-u", user, "-U", user] for user in ("builder", "qfgate", "checker")
    ]


def test_ps_combines_effective_and_real_uid_selection():
    try:
        result = subprocess.check_output(
            ["ps", "-L", "-u", str(os.geteuid()), "-U", str(os.getuid()),
             "-o", "pid=,lwp=,stat=,comm="],
            text=True,
        )
    except FileNotFoundError:
        pytest.skip("ps is unavailable")
    assert os.getpid() in {int(line.split()[0]) for line in result.splitlines()}


@pytest.mark.parametrize("user", ["builder", "checker", "qfgate"])
@pytest.mark.parametrize(
    ("processes", "ps_status", "zombies", "survivors"),
    [
        ("  123 123 Z chromium\n  456 456 Zs chrome_crashpad\n", 0, 2, []),
        ("  789 789 S chromium\n", 0, 0, ["  789 789 S chromium"]),
        ("", 1, 0, []),
        ("  321 321 T chromium\n", 0, 0, ["  321 321 T chromium"]),
        ("  654 654 D chromium\n  123 123 Z chromium\n", 0, 1, ["  654 654 D chromium"]),
        ("  123 123 Z chromium\n  123 124 S chromium\n", 0, 1, ["  123 124 S chromium"]),
        ("", 2, 0, "ERROR"),
        ("ERR", 1, 0, "ERROR"),
        ("unexpected output", 1, 0, "ERROR"),
        ("\n", 1, 0, "ERROR"),
    ],
)
def test_survivor_check(workflow, tmp_path, user, processes, ps_status, zombies, survivors):
    # "ERR" represents output on stderr with no stdout.
    body = "echo 'ps: error' >&2" if processes == "ERR" else f"printf '%s' {shlex.quote(processes)}"
    kill_log = tmp_path / "kills"
    stubs = {
        "pkill": (
            f'[ "$*" = "-KILL -u {user}" ] || [ "$*" = "-KILL -U {user}" ] || exit 3\n'
            f'echo "$2" >> {shlex.quote(str(kill_log))}\nexit 1'
        ),
        "sleep": '[ "$*" = "0.2" ]',
        "ps": (
            f'[ "$*" = "-L -u {user} -U {user} -o pid=,lwp=,stat=,comm=" ] || exit 3\n'
            f"{body}\nexit {ps_status}"
        ),
    }
    for name, script in stubs.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", _survivor_check(_build_check_code(workflow), user)],
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert {path.name for path in tmp_path.iterdir()} == {*stubs, kill_log.name}
    if survivors == "ERROR":
        assert kill_log.read_text().splitlines() == ["-u", "-U"]
        assert result.returncode == 2, result.stderr
        assert result.stdout.splitlines() == [f"ERROR qf-figure: ps failed for {user} (rc={ps_status})"]
        return
    expected = [f"note: {zombies} {user} zombie thread(s) left"]
    if survivors:
        expected += survivors + [f"FAIL qf-figure: {user} processes survived"]
    assert kill_log.read_text().splitlines() == ["-u", "-U"] * (5 if survivors else 1)
    assert result.returncode == (2 if survivors else 0), result.stderr
    assert result.stdout.splitlines() == expected


def test_build_check_python_isolation_flags(workflow):
    build_code = _build_check_code(workflow)
    assert re.search(r"python3 -E -s \.\./judge/check-figure\.py [^\n]*--no-write", build_code)
    assert "python3 -I ../judge/evidence_gate.py" in build_code


def test_build_check_rejects_symlinks_under_out(workflow):
    build_code = _build_check_code(workflow)
    assert "[ -L out ]" in build_code
    assert "find out -type l" in build_code
    assert "FAIL qf-figure: symlink under out/" in build_code


def test_build_check_restores_base_scripts_before_chmod(workflow):
    build_code = _build_check_code(workflow)
    # rm first: checkout alone would keep files the PR added under scripts/.
    rm_idx = build_code.index("rm -rf scripts\n")
    checkout_idx = build_code.index('git --git-dir=../src.git --work-tree=. checkout "$BASE_SHA" -- scripts')
    chown_idx = build_code.index("chown -R root:root .\n")
    chmod_idx = build_code.index("chmod -R a-w .\n")
    assert chown_idx < rm_idx < checkout_idx < chmod_idx


def test_build_check_creates_checker_and_qfgate_users(workflow):
    build_code = _build_check_code(workflow)
    assert "useradd --system --no-create-home --shell /usr/sbin/nologin" in build_code
    useradd_idx = build_code.index("useradd --system --no-create-home --shell /usr/sbin/nologin")
    header = build_code[:useradd_idx + 120]
    assert "checker" in header and "qfgate" in header


def test_symlinks_in_head_tree_are_rejected(workflow, tmp_path):
    fetch_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")
    )
    assert "git ls-tree -r HEAD" in fetch_code
    assert "^120000 " in fetch_code
    assert "FAIL qf-figure: symlinks in the PR tree" in fetch_code
    assert fetch_code.index("ls-tree -r HEAD") < fetch_code.index("../judge")

    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").symlink_to("/etc/passwd")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "symlink"], cwd=src, check=True)
    tree = subprocess.check_output(["git", "-C", str(src), "ls-tree", "-r", "HEAD"], text=True)
    assert any(line.startswith("120000 ") for line in tree.splitlines())


def test_renamed_justfile_still_triggers_rebuild_all(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    assert "--no-renames" in figures_step["run"]

    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "justfile").write_text("default:\n\techo ok\n", encoding="utf-8")
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    (src / "figures" / "fig2").mkdir(parents=True)
    (src / "figures" / "fig2" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    subprocess.run(["git", "mv", "justfile", "justfile.moved"], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "rename"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    result = subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1", "fig2"]


def test_bridge_relay_is_killed_after_fetch(workflow):
    bridge_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "bridge")
    )
    fetch_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")
    )
    assert 'echo "$!" > qf-bridge.pid' in bridge_code
    assert 'kill "$(cat ../qf-bridge.pid)"' in fetch_code
    assert "rm -f ../qf-bridge.pid" in fetch_code
    assert "http://127.0.0.1:3000/api/v1/version" in fetch_code


def test_manifests_and_source_md_are_read_from_git_objects(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    build_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    )
    assert 'git show "$BASE_SHA:figures/$name/evidence.toml"' in build_code
    assert 'git show "$HEAD_SHA:figures/$name/evidence.toml"' in build_code
    assert 'cp "figures/$name/evidence.toml"' not in build_code

    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    # Tamper with working tree SOURCE.md; figures step must read HEAD git object, not filesystem.
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: yes\n---\n", encoding="utf-8")

    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    result = subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1"]


def test_indented_invention_key_is_not_skipped(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\nmeta:\n  invention: yes\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "figures" / "fig1" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    result = subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1"]


def test_git_exit_codes_are_checked_explicitly(workflow):
    fetch_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "fetch")
    )
    assert 'git cat-file -e "$HEAD_SHA^{commit}" || {' in fetch_code
    assert 'git cat-file -e "$BASE_SHA^{commit}" || {' in fetch_code
    assert 'git cat-file -e "$HEAD_SHA^{commit}" &&' not in fetch_code

    build_code = non_comment_lines(
        next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "build+check")
    )
    assert "if git diff --quiet" not in build_code
    assert 'git diff --quiet "$BASE_SHA" "$HEAD_SHA" -- "figures/$name/evidence.toml" || rc=$?' in build_code
    assert '[ "$rc" -eq 0 ]' in build_code
    assert '[ "$rc" -eq 1 ]' in build_code
    assert "exit 2" in build_code


def test_build_check_moves_git_dir_before_builder_chown(workflow):
    build_code = _build_check_code(workflow)
    mv_idx = build_code.index("mv .git ../src.git")
    chown_git_idx = build_code.index("chown -R root:root ../src.git", mv_idx)
    chmod_git_idx = build_code.index("chmod 0700 ../src.git", mv_idx)
    chown_builder_idx = build_code.index("chown -R builder:builder .")
    assert mv_idx < chown_git_idx < chown_builder_idx
    assert mv_idx < chmod_git_idx < chown_builder_idx


def test_build_check_git_commands_after_mv_use_external_git_dir(workflow):
    build_code = _build_check_code(workflow)
    mv_idx = build_code.index("mv .git ../src.git")
    after_mv = build_code[mv_idx:]
    for line in after_mv.splitlines():
        stripped = line.lstrip()
        if stripped == "git -C vendor/anatomy checkout --quiet -- examples":
            continue
        if stripped.startswith("git "):
            assert "--git-dir=../src.git" in stripped, f"git command after mv must pass --git-dir=../src.git: {stripped}"


def test_workflow_never_uses_wildcard_safe_directory(workflow):
    for step, script in run_steps(workflow):
        # safe.directory is set through GIT_CONFIG_KEY_n / GIT_CONFIG_VALUE_n, on separate lines.
        assert not re.search(r"safe\.directory\s*=?\s*['\"]?\*", script), f"{step}: wildcard safe.directory"
        for value in re.findall(r"GIT_CONFIG_VALUE_\d+=(\S+)", script):
            assert "*" not in value, f"{step}: wildcard git config value {value}"
            assert value == '"$gitdir_abs"', f"{step}: safe.directory must be the exact src.git path"


def test_build_check_cleans_builder_temp_files_before_check(workflow):
    build_code = _build_check_code(workflow)
    pkill_idx = build_code.index("pkill -KILL -u builder")
    delete_idx = build_code.index("-user builder -delete")
    fail_idx = build_code.index("FAIL qf-figure: builder files left in temp dirs")
    check_idx = build_code.index("check-figure.py")
    assert pkill_idx < delete_idx < fail_idx < check_idx


def test_build_check_removes_nested_git_before_lock(workflow):
    build_code = _build_check_code(workflow)
    prune_idx = build_code.index("find . -name .git -prune -exec rm -rf {} +")
    lock_idx = build_code.index("chmod -R a-w .\n")
    assert prune_idx < lock_idx


def test_build_check_checker_git_self_check_before_loop(workflow):
    build_code = _build_check_code(workflow)
    fail_idx = build_code.index("FAIL qf-figure: checker cannot read git metadata")
    check_idx = build_code.index("check-figure.py")
    assert fail_idx < check_idx


def test_builder_temp_cleanup_covers_all_shared_dirs_and_spares_the_checkout(workflow):
    build_code = _build_check_code(workflow)
    assert "for d in /tmp /var/tmp /dev/shm; do" in build_code
    guard_idx = build_code.index("FAIL qf-figure: job workspace is under a shared temp dir")
    assert re.search(r'case "\$\(pwd -P\)/" in\n\s*/tmp/\*\|/var/tmp/\*\|/dev/shm/\*\)', build_code)
    assert guard_idx < build_code.index("-user builder -delete")


def _run_figures_step(workflow, tmp_path: Path, base_sha: str, head_sha: str) -> subprocess.CompletedProcess:
    figures_step = next(s for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    env = {**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha}
    return subprocess.run(
        ["/bin/bash", "-c", figures_step["run"]],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_legacy_figure_without_source_md_at_base_is_skipped(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "legacy-fig").mkdir(parents=True)
    (src / "figures" / "legacy-fig" / "build.mjs").write_text("// base\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "figures" / "legacy-fig" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["skip legacy-fig: legacy (no SOURCE.md at base)"]
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == []


def test_deleting_source_md_does_not_opt_out_gated_figure(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "figures" / "fig1").mkdir(parents=True)
    (src / "figures" / "fig1" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    subprocess.run(["git", "rm", "-q", "figures/fig1/SOURCE.md"], cwd=src, check=True)
    # git rm removes the now-empty dir; recreate it for the changed build file.
    (src / "figures" / "fig1").mkdir(parents=True, exist_ok=True)
    (src / "figures" / "fig1" / "build.mjs").write_text("// changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["fig1"]


@pytest.mark.parametrize("base_blob", [False, True])
def test_new_figure_without_source_md_fails(workflow, tmp_path, base_blob):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    figure = src / "figures" / "new-fig"
    if base_blob:
        figure.parent.mkdir()
        figure.write_text("base blob\n", encoding="utf-8")
    (src / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    if base_blob:
        figure.unlink()
    (src / "figures" / "new-fig").mkdir(parents=True)
    (src / "figures" / "new-fig" / "build.mjs").write_text("// new\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode != 0
    assert "FAIL qf-figure: new figure new-fig has no SOURCE.md" in result.stdout + result.stderr


def test_rebuild_all_skips_legacy_figures(workflow, tmp_path):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (src / "justfile").write_text("default:\n\techo ok\n", encoding="utf-8")
    (src / "figures" / "legacy-fig").mkdir(parents=True)
    (src / "figures" / "legacy-fig" / "build.mjs").write_text("// legacy\n", encoding="utf-8")
    (src / "figures" / "normal-fig").mkdir(parents=True)
    (src / "figures" / "normal-fig" / "SOURCE.md").write_text("---\ninvention: no\n---\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    (src / "justfile").write_text("default:\n\techo changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["skip legacy-fig: legacy (no SOURCE.md at base)"]
    assert (tmp_path / "figures.list").read_text(encoding="utf-8").splitlines() == ["normal-fig"]


@pytest.mark.parametrize("invention", ["no", "yes"])
def test_figure_moved_into_legacy_directory(workflow, tmp_path, invention):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    figure = src / "figures" / "fig1"
    legacy = src / "figures" / "legacy"
    figure.mkdir(parents=True)
    legacy.mkdir()
    (figure / "SOURCE.md").write_text(f"---\ninvention: {invention}\n---\n", encoding="utf-8")
    (figure / "build.mjs").write_text("// build\n", encoding="utf-8")
    (legacy / "README.md").write_text("legacy\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    subprocess.run(
        ["git", "mv", "figures/fig1/SOURCE.md", "figures/fig1/build.mjs", "figures/legacy"],
        cwd=src,
        check=True,
    )
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    result = _run_figures_step(workflow, tmp_path, base_sha, head_sha)
    if invention == "yes":
        # The marked SOURCE.md is still under figures/ (now figures/legacy): the 3.5 tripwire fails it.
        assert result.returncode == 1
        assert "FAIL qf-figure: 1 figure(s) under figures/ marked invention: yes" in result.stderr
    else:
        assert result.returncode == 1
        assert "FAIL qf-figure: gated figure fig1 removed or moved in this PR" in result.stderr


@pytest.mark.parametrize(
    "base_contents,head_contents,expected,fail_message",
    [
        pytest.param("value = 1\n", "value = 1\n", "value = 1\n", None, id="unchanged"),
        pytest.param("value = 1\n", "value = 2\n", "value = 2\n", None, id="changed"),
        pytest.param(None, "value = 2\n", "value = 2\n", None, id="added"),
        pytest.param("value = 1\n", None, None, "deleted in this PR", id="deleted"),
        pytest.param(None, None, None, "missing", id="missing"),
    ],
)
def test_manifest_loop(workflow, tmp_path, base_contents, head_contents, expected, fail_message):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    manifest = src / "figures" / "fig1" / "evidence.toml"
    manifest.parent.mkdir(parents=True)
    refs = {}
    numerals = manifest.parent / "numerals.json"
    for ref, contents in (("BASE_SHA", base_contents), ("HEAD_SHA", head_contents)):
        if contents is not None:
            manifest.write_text(contents, encoding="utf-8")
        else:
            manifest.unlink(missing_ok=True)
        numerals.write_text('{"1": "a"}\n', encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=src, check=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", ref], cwd=src, check=True)
        refs[ref] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    # Distinguish committed contents from the working copy.
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("value = 3\n", encoding="utf-8")
    numerals.write_text('{"tampered": 1}\n', encoding="utf-8")
    build_code = _build_check_code(workflow)
    start = build_code.index('for name in "${FIGURES[@]}"; do\n')
    end = build_code.index("\ndone\n", start)
    loop = build_code[start : end + len("\ndone\n")]
    result = subprocess.run(
        ["/bin/bash", "-eu", "-c", "FIGURES=(fig1)\n" + loop],
        cwd=src,
        env={**os.environ, **refs},
        text=True,
        capture_output=True,
        check=False,
    )

    output = manifests / "fig1.toml"
    if fail_message is None:
        assert result.returncode == 0, result.stdout + result.stderr
        assert output.read_text(encoding="utf-8") == expected
        assert (manifests / "fig1.numerals.json").read_text(encoding="utf-8") == '{"1": "a"}\n'
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout.strip() == f"FAIL qf-figure: figures/fig1/evidence.toml {fail_message}"
        assert not output.exists()


def test_manifest_loop_rejects_a_non_file_manifest(workflow, tmp_path):
    # evidence.toml committed as a directory must FAIL, not be read with git show (a tree listing).
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (tmp_path / "manifests").mkdir()
    (src / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()
    tree = src / "figures" / "fig1" / "evidence.toml"
    tree.mkdir(parents=True)
    (tree / "inner").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    build_code = _build_check_code(workflow)
    start = build_code.index('for name in "${FIGURES[@]}"; do\n')
    end = build_code.index("\ndone\n", start)
    loop = build_code[start : end + len("\ndone\n")]
    result = subprocess.run(
        ["/bin/bash", "-eu", "-c", "FIGURES=(fig1)\n" + loop],
        cwd=src,
        env={**os.environ, "BASE_SHA": base_sha, "HEAD_SHA": head_sha},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.strip() == "FAIL qf-figure: figures/fig1/evidence.toml is not a regular file"
    assert not (tmp_path / "manifests" / "fig1.toml").exists()


def test_build_check_guards_git_show_with_ls_tree(workflow):
    build_code = _build_check_code(workflow)
    for ref in ("BASE_SHA", "HEAD_SHA"):
        lookup = build_code.index(f'git ls-tree "${ref}" -- "$manifest"')
        show = build_code.index(f'git show "${ref}:figures/$name/evidence.toml"')
        assert lookup < show

    figures_code = next(s["run"] for s in workflow["jobs"]["figure"]["steps"] if s.get("name") == "figures")
    assert "FAIL qf-figure: new figure {name} has no SOURCE.md" in figures_code


def _run_staging_loop(workflow, src: Path, refs: dict) -> subprocess.CompletedProcess:
    build_code = _build_check_code(workflow)
    start = build_code.index('for name in "${FIGURES[@]}"; do\n')
    end = build_code.index("\ndone\n", start)
    loop = build_code[start : end + len("\ndone\n")]
    return subprocess.run(
        ["/bin/bash", "-eu", "-c", "FIGURES=(x)\n" + loop],
        cwd=src,
        env={**os.environ, **refs},
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize("mode", ["absent", "present", "directory"])
def test_numerals_json_is_required_and_staged_from_head(workflow, tmp_path, mode):
    if not Path("/bin/bash").is_file():
        pytest.skip("/bin/bash is unavailable")
    src = tmp_path / "src"
    _init_git_repo(src)
    (tmp_path / "manifests").mkdir()
    figure = src / "figures" / "x"
    figure.mkdir(parents=True)
    (figure / "evidence.toml").write_text("value = 1\n", encoding="utf-8")
    if mode == "present":
        (figure / "numerals.json").write_text('{"1": "a"}\n', encoding="utf-8")
    elif mode == "directory":
        (figure / "numerals.json").mkdir()
        (figure / "numerals.json" / "inner").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "head"], cwd=src, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()
    # The working copy must not be what gets staged.
    if mode == "present":
        (figure / "numerals.json").write_text('{"tampered": 1}\n', encoding="utf-8")

    result = _run_staging_loop(workflow, src, {"BASE_SHA": sha, "HEAD_SHA": sha})
    output = tmp_path / "manifests" / "x.numerals.json"
    if mode == "present":
        assert result.returncode == 0, result.stdout + result.stderr
        assert output.read_text(encoding="utf-8") == '{"1": "a"}\n'
    elif mode == "absent":
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout.strip() == "FAIL qf-figure: figures/x/numerals.json missing"
        assert not output.exists()
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout.strip() == "FAIL qf-figure: figures/x/numerals.json is not a regular file"
        assert not output.exists()


@pytest.mark.parametrize("kind", ["link", "parent", "large", "invalid", "scalar", "nan", "valid"])
def test_solids_handoff(workflow, tmp_path, kind):
    src = tmp_path / "src"
    folder = src / "out/x"
    folder.mkdir(parents=True)
    (tmp_path / "measure").mkdir()
    solids = folder / "solids.json"
    solids.write_text('{"data":[]}')
    if kind == "link":
        solids.rename(folder / "other")
        solids.symlink_to("other")
    elif kind == "parent":
        folder.rename(src / "other")
        folder.symlink_to("../other")
    elif kind == "large":
        with solids.open("ab") as stream:
            stream.truncate(64 * 1024 * 1024 + 1)
    elif kind != "valid":
        solids.write_text({"invalid": "{", "scalar": "1", "nan": "[NaN]"}[kind])
    code = _build_check_code(workflow)
    handoff = code[code.index("workspace="):code.index("if [ -L out")]
    result = subprocess.run(
        ["bash", "-eu", "-c", 'FIGURES=(x)\nchown() { echo "$@"; }\n' + handoff],
        cwd=src, text=True, capture_output=True,
    )
    copy = tmp_path / "measure/x/solids.json"
    if kind == "valid":
        assert result.returncode == 0, result.stderr
        assert copy.read_bytes() == solids.read_bytes()
        assert copy.stat().st_mode & 0o777 == 0o444
        assert result.stdout.strip() == f"root:root {copy}"
    else:
        assert result.returncode == 1
        assert result.stdout.strip() == "FAIL qf-figure: solids.json invalid for x"
        assert not copy.exists()


@pytest.mark.parametrize("drift", [None, "to-cad.sh", "patent.sh", "head:to-cad.sh", "head:patent.sh"])
def test_isolated_build_and_gate(workflow, tmp_path, drift):
    step = next(s for s in workflow["jobs"]["figure"]["steps"] if s["name"] == "build+check")
    assert step["env"]["TOCAD_SHA256"] == "91d2a1f4725c82ec0bbf34be76858e6ea97490b83507f26fa39f4a60052cd904"
    assert step["env"]["PATENT_SH_SHA256"] == "d2dd97f43d2bd3806577229f0cd238dc3a82565b493ede242c7d6db07e06ff0e"
    src = tmp_path / "src"
    _init_git_repo(src)
    scripts = src / "scripts"
    scripts.mkdir()
    (src / "justfile").touch()
    # Absolute tool paths, as the image's ENV gives them (the template refuses relative ones).
    env = dict(os.environ, FREECAD_CMD=str(tmp_path / "trusted/cad"), CHROME_PATH=str(tmp_path / "trusted/chrome"))
    for key, filename in [("TOCAD_SHA256", "to-cad.sh"), ("PATENT_SH_SHA256", "patent.sh")]:
        env[key] = hashlib.sha256(filename.encode()).hexdigest()
        (scripts / filename).write_text("changed" if drift == filename else filename)
    (scripts / "patent-sheet.py").write_text('open(os.environ["PATENT_OUT"]+".html","w").write("BASE")')
    # Like the real solids2cad.py, CAD_OUT is a stem: it writes <stem>.step (and <stem>-bodies/).
    (scripts / "solids2cad.py").write_text(
        'cp "$SOLIDS_IN" "$CAD_OUT.step"; mkdir -p "$CAD_OUT-bodies"; echo body > "$CAD_OUT-bodies/01.stl"')
    (scripts / "export-solids.mjs").write_text('bash -eu "$1" "$2"')
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=src, check=True)
    env["BASE_SHA"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()
    (scripts / "patent-sheet.py").write_text("HEAD")
    if drift and drift.startswith("head:"):
        # BASE's wrappers match the pins; the PR itself changes one of them.
        (scripts / drift[len("head:"):]).write_text("changed in the PR")
    subprocess.run(["git", "commit", "-qam", "head"], cwd=src, check=True)
    env["HEAD_SHA"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()

    builder = tmp_path / "builder"
    trusted = tmp_path / "trusted"
    judge = tmp_path / "judge"
    for folder in (builder, trusted, judge, src / "figures/x"):
        folder.mkdir(parents=True)

    def executable(path, body):
        path.write_text("#!/bin/bash -eu\n" + body)
        path.chmod(0o755)

    executable(builder / "node", 'bash -eu "$@"')
    executable(builder / "git", 'test "$*" = "-C vendor/anatomy checkout --quiet -- examples"')
    (src / "figures/x/build.mjs").write_text(r'''
echo planted > scripts/patent-sheet.py
for d in "${PATH%%:*}" "$HOME"; do
  printf '#!/bin/bash\ntouch "%s/planted"\n' "$PWD" > "$d/chrome"
  chmod +x "$d/chrome"
done
mkdir -p out/x
echo '[]' > "$1"
''')
    executable(trusted / "cad", r'''
test "$PWD/solids.json" = "$SOLIDS_IN"
test "$HOME" != "$TMPDIR"
test "$(stat -c %a "$HOME" "$TMPDIR" "$PWD" | sort -u)" = 700
if [[ $1 == -c ]]; then
  test "$PATENT_SCRIPTS" = "$(cd ../../tooling/scripts && pwd)"
  python3 -I -c "import os; $2"
else
  bash -eu "$1"
fi
''')
    executable(trusted / "chrome", r'''
cp "${5#file://}" "${4#--print-to-pdf=}"
sleep 10 </dev/null >/dev/null 2>&1 &
echo $! > child
''')
    (judge / "evidence_gate.py").write_text(r'''
import sys
from pathlib import Path
assert sys.argv[1:] == ["check", "--manifest", "../manifests/x.toml", "--tracked-numerals",
                       "../manifests/x.numerals.json", "--build-dir", "../measure/x", "--stem", "x"]
dest = Path("../measure/x")
pid = (dest / "child").read_text().strip()
status = Path("/proc") / pid / "stat"
assert not status.exists() or status.read_text().split()[2] == "Z"
assert (dest / "patent/x.pdf").read_text() == "BASE"
assert (dest / "x.step").read_text().strip() == "[]"  # the stem lands inside the measure dir
assert (dest / "x-bodies/01.stl").read_text().strip() == "body"
# The checker's layout in the tree: out/<name>/<name>.step, <name>-bodies/ and patent/.
assert Path("out/x/x.step").read_text().strip() == "[]"
assert Path("out/x/x-bodies/01.stl").read_text().strip() == "body"
assert Path("out/x/patent/x.pdf").read_text() == "BASE"
print("gate ran")
''')
    code = _build_check_code(workflow)
    build = code[code.index("rm -rf scripts justfile"):code.index("chown -R root:root .\n")]
    gate = code[code.rindex('for name in "${FIGURES[@]}"; do'):]
    # Scope process selection to the child started by the fake browser.
    shim = r'''
FIGURES=(x)
QF_SHARED_TMP=../builder-temp
mkdir "$QF_SHARED_TMP" ../builder-home
chown() { :; }
runuser() {
  local user=$2
  shift 3
  # Permission probes as builder: nothing in this fixture is builder-writable.
  if [[ $1 == test ]]; then [[ $2 == "!" ]] && return 0; return 1; fi
  local bin=$PWD/../trusted
  if [[ $user == builder ]]; then bin=$PWD/../builder; fi
  local args=() arg
  for arg; do
    case "$arg" in
      PATH=*) arg="PATH=$bin:${arg#PATH=}" ;;
      HOME=/tmp/builder) arg="HOME=$PWD/../builder-home" ;;
    esac
    args+=("$arg")
  done
  "${args[@]}"
}
find() {
  if [[ $1 == "$QF_SHARED_TMP" ]]; then return 0; fi
  command find "$@"
}
pkill() {
  [[ $3 == qfgate ]] || return 1
  kill -KILL "$(cat ../measure/x/child)" 2>/dev/null || return 1
}
ps() {
  [[ $3 == qfgate ]] || return 1
  command ps -L -p "$(cat ../measure/x/child)" -o pid=,lwp=,stat=,comm=
}
'''
    result = subprocess.run(["bash", "-eu", "-c", shim + build + gate], cwd=src,
                            env=env, capture_output=True, text=True, timeout=15)
    tooling = tmp_path / "tooling/scripts/patent-sheet.py"
    assert "BASE" in tooling.read_text()
    assert tooling.stat().st_mode & 0o222 == 0
    if drift and drift.startswith("head:"):
        # The PR that changes a wrapper fails itself, before any build runs.
        assert result.returncode == 2, result.stderr
        assert ("ERROR qf-figure: build wrappers changed in this PR; update the Refinery template and re-copy first"
                in result.stdout)
        assert not (builder / "chrome").exists()
    elif drift:
        assert result.returncode == 2, result.stderr
        assert "ERROR qf-figure: build wrappers changed; update the template's phase commands and hashes" in result.stdout
        assert not (builder / "chrome").exists()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "gate ran" in result.stdout
        assert (scripts / "patent-sheet.py").read_text().strip() == "planted"
        assert (builder / "chrome").exists() and (tmp_path / "builder-home/chrome").exists()
        assert not (src / "planted").exists()


@pytest.mark.parametrize("case,expect", [
    ("clean", None),
    ("relative", "ERROR qf-figure: FREECAD_CMD/CHROME_PATH must be absolute paths from the image"),
    ("not-executable", "is not executable"),
    ("builder-writable", "is writable by builder"),
])
def test_tool_paths_come_from_the_image_and_are_not_builder_writable(workflow, tmp_path, case, expect):
    code = _build_check_code(workflow)
    start = code.index('for tool in "${FREECAD_CMD:-}" "${CHROME_PATH:-}"; do')
    end = code.index("done", code.index("done", start) + 4) + len("done")
    snippet = code[start:end]
    tools = tmp_path / "opt/bin"
    tools.mkdir(parents=True)
    for name in ("freecadcmd", "chromium-ci"):
        (tools / name).write_text("#!/bin/sh\n")
        (tools / name).chmod(0o755)
    freecad, chrome = str(tools / "freecadcmd"), str(tools / "chromium-ci")
    if case == "relative":
        freecad = "freecadcmd"
    if case == "not-executable":
        (tools / "chromium-ci").chmod(0o644)
    writable = str(tools) if case == "builder-writable" else "/nonexistent"
    # runuser shim: "test -w P" as builder succeeds only for the path this case marks builder-writable.
    shim = f'runuser() {{ shift 3; [[ $1 == test && $2 == -w ]] && {{ [[ $3 == "{writable}" ]]; return; }}; "$@"; }}\n'
    result = subprocess.run(["bash", "-eu", "-c", shim + snippet],
                            env=dict(os.environ, FREECAD_CMD=freecad, CHROME_PATH=chrome),
                            capture_output=True, text=True, timeout=10)
    if expect is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode == 2 and expect in result.stdout, result.stdout + result.stderr
