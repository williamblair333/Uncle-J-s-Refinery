import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("path", ["install.sh", "healthcheck.sh", "features/stack-alerts/install.sh",
                                  "lib/feature-helpers.sh", "lib/nvidia.sh"])
def test_shell_syntax(path):
    subprocess.run(["bash", "-n", ROOT / path], check=True)


def run(tmp_path, script, *args):
    return subprocess.run(["bash", "-c", script, str(tmp_path / "install.sh"), *args],
                          cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                          input="", text=True, capture_output=True)


@pytest.mark.parametrize("gpu", [0, 1, None])
def test_yes(tmp_path, gpu):
    (tmp_path / "lib").symlink_to(ROOT / "lib")
    (tmp_path / "config").mkdir()
    if gpu is not None:
        (tmp_path / "config/install-defaults.env").write_text("CONTEXT7_API_KEY=testonly\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/ask-local-up.sh").write_text("touch launched")
    src = (ROOT / "install.sh").read_text()
    script = src.split("# ── Self-update Phase A")[0].replace('${BASH_SOURCE[0]}', '$0')
    script += '\ndocker() { :; }\n'
    fake_pci(tmp_path, "0x030200" if gpu is not None else "0x040300")
    script += 'SYSFS_ROOT=$HOME/sys\nlspci() { echo NVIDIA; }\n'
    if gpu is None:
        script += 'nvidia-smi() { return 127; }\n'
    else:
        script += f'nvidia-smi() {{ return {gpu}; }}\n'
    script += src[src.index("# --- 5a-2"):src.index("# --- 5b.")]
    script = script.replace('source "$STACK_ROOT/lib/nvidia.sh"', isolated_nvidia())
    script += '\nPATH=/usr/bin:/bin CLAUDE_DIR=$HOME SKIP_CONTEXT7=0\n' + src[src.index("# --- 6d."):]
    result = run(tmp_path, script, "--yes")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "launched").exists() == (gpu == 0)
    log = (tmp_path / "state/install-skipped.log").read_text()
    if gpu is None:
        assert "no NVIDIA" in log
        assert "Context7 API key missing" in log and not (tmp_path / ".env").exists()
    else:
        assert "testonly" in (tmp_path / ".env").read_text()
    assert "testonly" not in log + result.stdout + result.stderr
    if gpu:
        assert "driver" in log and "skipped" not in log
        assert "nvidia-smi" in log and "ask-local-up.sh" in log


@pytest.mark.parametrize("state", ["not-set-up", "on", "off"])
def test_install_dreaming_skip(tmp_path, state):
    (tmp_path / "lib").symlink_to(ROOT / "lib")
    directory = tmp_path / "state"
    directory.mkdir()
    if state == "on":
        (directory / "dreaming.env").touch()
    elif state == "off":
        (directory / "disabled-features").write_text("dreaming\n")
    src = (ROOT / "install.sh").read_text()
    script = src.split("# ── Self-update Phase A")[0].replace('${BASH_SOURCE[0]}', '$0')
    script += src[src.index("# --- 6c."):src.index("# --- 6d.")]
    path = directory / "install-skipped.log"
    path.write_text("previous run\n")
    for _ in range(2):
        result = run(tmp_path, script, "--yes")
        assert result.returncode == 0, result.stderr
        if state == "not-set-up":
            assert "dreaming not installed" in result.stderr
    log = path.read_text()
    assert log.startswith("previous run\n")
    lines = [line for line in log.splitlines() if "dreaming not installed" in line]
    if state == "not-set-up":
        assert len(lines) == 1
        assert f"{tmp_path}/features/dreaming/install.sh" in lines[0]
    else:
        assert not lines


def test_install_ask_local_no_nvidia_skip_once(tmp_path):
    (tmp_path / "lib").symlink_to(ROOT / "lib")
    fake_pci(tmp_path, "0x030200", vendor="0x1002")
    src = (ROOT / "install.sh").read_text()
    script = src.split("# ── Self-update Phase A")[0].replace('${BASH_SOURCE[0]}', '$0')
    script += '\ndocker() { :; }\nSYSFS_ROOT=$HOME/sys\nlspci() { :; }\nnvidia-smi() { return 127; }\n'
    script += src[src.index("# --- 5a-2"):src.index("# --- 5b.")]
    script = script.replace('source "$STACK_ROOT/lib/nvidia.sh"', isolated_nvidia())
    path = tmp_path / "state/install-skipped.log"
    path.parent.mkdir()
    path.write_text("previous run\n")
    warning = "ask_local skipped: no NVIDIA hardware detected"
    for _ in range(2):
        result = run(tmp_path, script, "--yes")
        assert result.returncode == 0, result.stderr
        assert warning in result.stderr
    lines = path.read_text().splitlines()
    assert "previous run" in lines
    assert sum(warning in line for line in lines) == 1


def test_failure_summary_preserves_previous_runs(tmp_path):
    (tmp_path / "lib").symlink_to(ROOT / "lib")
    (tmp_path / "state").mkdir()
    log = tmp_path / "state/install-skipped.log"
    log.write_text("previous run\n")
    src = (ROOT / "install.sh").read_text()
    script = src.split("# ── Self-update Phase A")[0].replace('${BASH_SOURCE[0]}', '$0')
    result = run(tmp_path, script + '\nstep "sync"\nfalse', "--yes")
    assert result.returncode == 1
    old, new = log.read_text().splitlines()
    assert old == "previous run" and old not in result.stdout
    assert new in result.stdout and new.startswith("sync |") and new.endswith("install.sh --yes")


def test_lint_wrong_directory(tmp_path):
    result = run(tmp_path, f'python3 "{ROOT}/scripts/tools.py" lint')
    assert result.returncode != 0
    assert "no justfile" in result.stderr and "directory containing" in result.stderr


@pytest.mark.parametrize("mode,evidence,expected", [
    ("auto", "", "skip"), ("auto", "ps", "fail"), ("auto", "volume", "fail"),
    ("1", "", "fail"), ("0", "ps", "remote"), ("yes", "", "invalid"),
])
def test_cloned_langfuse(tmp_path, mode, evidence, expected):
    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/bash
case "$*" in
    "ps -a --format {{.Names}}"|"volume ls --format {{.Name}}") ;;
    *) exit 2 ;;
esac
if [[ $1 == "$EVIDENCE" ]]; then echo stack-langfuse-db; else echo other; fi
""")
    docker.chmod(0o755)
    src = (ROOT / "healthcheck.sh").read_text()
    script = src[src.index("_langfuse_local()"):src.index("check_langfuse_sdk()")]
    result = run(tmp_path, script + """
REPO_ROOT=$HOME
step() { :; }
na() { echo "$*"; }
ok() { echo "$*"; }
bad() { echo "$*"; }
hint() { :; }
record_fail() { echo "$*"; }
_langfuse_configured() { [[ $EVIDENCE == volume ]] || echo configured; }
curl() { echo "$*" > "$HOME/url"; echo '{"status":"OK"}'; }
export EVIDENCE=$2 PATH=$HOME:$PATH
LANGFUSE_HOST=https://remote.example/
LANGFUSE_LOCAL=$1
check_langfuse_compose
check_langfuse_api
""", mode, evidence)
    assert ("langfuse-compose-missing" in result.stdout) == (expected == "fail")
    if expected == "skip":
        assert "compose not set up on this host" in result.stdout
        assert "API not set up on this host" in result.stdout
    elif expected == "remote":
        assert "https://remote.example/api/public/health" in (tmp_path / "url").read_text()
    elif expected == "invalid":
        assert "LANGFUSE_LOCAL" in result.stdout and "auto" in result.stdout
        assert "0" in result.stdout and "1" in result.stdout and "langfuse-local" in result.stdout


def isolated_nvidia():
    src = (ROOT / "lib/nvidia.sh").read_text()
    return src.replace("/dev/nvidia0", "/missing").replace("/proc/driver/nvidia", "/missing")


def fake_pci(tmp_path, pci_class, vendor="0x10de"):
    device = tmp_path / "sys/bus/pci/devices/0000:00:01.0"
    device.mkdir(parents=True)
    (device / "vendor").write_text(vendor + "\n")
    (device / "class").write_text(pci_class + "\n")


@pytest.mark.parametrize("vendor,pci_class,hardware", [
    ("0x10de", "0x030000", True), ("0x10de", "0x040300", False), ("0x1002", "0x030000", False)])
def test_driver_failure(tmp_path, vendor, pci_class, hardware):
    fake_pci(tmp_path, pci_class, vendor)
    src = (ROOT / "healthcheck.sh").read_text()
    functions = re.findall(r"^\w+\(\) \{.*?^\}", src, re.M | re.S)
    script = isolated_nvidia() + "\n" + "\n".join(functions)
    result = run(tmp_path, script + """
step() { :; }
na() { echo "NA $*"; }
bad() { echo "$*"; }
hint() { echo "$*"; }
record_fail() { echo "FAIL $*"; }
SYSFS_ROOT=$HOME/sys
lspci() { echo NVIDIA; }
nvidia-smi() { echo probe >> probes; return 1; }
check_gpu_containers
check_ask_local_backend
check_llama_heretic_backend
""")
    if hardware:
        assert result.stdout.count("FAIL nvidia-driver") == 1
        assert (tmp_path / "probes").read_text() == "probe\n"
    else:
        assert "NA" in result.stdout and "no NVIDIA" in result.stdout
        assert "FAIL" not in result.stdout


def installer(tmp_path):
    (tmp_path / "lib").symlink_to(ROOT / "lib")
    src = (ROOT / "install.sh").read_text()
    return src.split("# ── Self-update Phase A")[0].replace('${BASH_SOURCE[0]}', '$0'), src


def test_clean_run(tmp_path):
    prefix, _ = installer(tmp_path)
    result = run(tmp_path, prefix, "--yes")
    assert result.returncode == 0 and "Not done" not in result.stdout


def test_one_arg_warning(tmp_path):
    prefix, _ = installer(tmp_path)
    result = run(tmp_path, prefix + '\nwarn example\necho survived')
    assert result.returncode == 0 and "survived" in result.stdout


def test_context7_declined(tmp_path):
    prefix, src = installer(tmp_path)
    result = run(tmp_path, prefix + '\nCLAUDE_DIR=$HOME SKIP_CONTEXT7=0\nread() { return 0; }\n'
                 + src[src.index("# --- 6d."):])
    assert result.returncode == 0 and "Not done" not in result.stdout
    assert "Context7 API key skipped" in result.stdout


@pytest.mark.parametrize("overwrite", ["y", "n"])
def test_telegram(tmp_path, overwrite):
    prefix, src = installer(tmp_path)
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=old\n")
    script = prefix + f"\nOVERWRITE_TELEGRAM={overwrite} TELEGRAM_BOT_TOKEN=x TELEGRAM_CHAT_ID=y\n"
    result = run(tmp_path, script + src[src.index("_tg_configured=0"):src.index("# --- 6d.")], "--yes")
    assert result.returncode == 0
    if overwrite == "n":
        assert "Not done" not in result.stdout
    else:
        assert "features/stack-alerts/install.sh" in result.stdout


def test_warning_fixes(tmp_path):
    prefix, src = installer(tmp_path)
    result = run(tmp_path, prefix + src[src.index("# --- 6c."):src.index("_tg_configured=0")], "--yes")
    assert ".git" in result.stdout and "| manual:" in result.stdout
    assert 'local fix=${2:-$retry}' not in src


def test_prompt_defaults(tmp_path):
    prefix, src = installer(tmp_path)
    result = run(tmp_path, prefix + """
read() { echo "$2"; }
prompt_value Time 09:00 ALERT_SEND_TIME
prompt_value Minutes 60 ALERT_EXPIRY_MINUTES
prompt_value Token hidden TELEGRAM_BOT_TOKEN secret
""")
    assert "[09:00]" in result.stdout and "[60]" in result.stdout and "hidden" not in result.stdout
    assert "Context7 API key (press Enter to skip)" in src


def test_default_credentials():
    example = (ROOT / "config/install-defaults.env.example").read_text()
    for name in ("INSTALL_DEFAULT_EMAIL", "INSTALL_DEFAULT_PASSWORD"):
        assert f"{name}=''" in example


def test_credential_prompts(tmp_path):
    prefix, _ = installer(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config/install-defaults.env").write_text(
        "INSTALL_DEFAULT_EMAIL=test@example.org\nINSTALL_DEFAULT_PASSWORD=hidden\n")
    result = run(tmp_path, prefix + """
read() { echo "$2"; }
prompt_value Email "" APP_EMAIL
prompt_value Password "" APP_PASSWORD
[[ $APP_EMAIL == test@example.org && $APP_PASSWORD == hidden ]]
""")
    assert result.returncode == 0 and "hidden" not in result.stdout + result.stderr


def test_exported_defaults_win(tmp_path):
    prefix, _ = installer(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config/install-defaults.env").write_text(
        "INSTALL_DEFAULT_EMAIL=file\nINSTALL_DEFAULT_PASSWORD=file\nCONTEXT7_API_KEY=file\nALERT_SEND_TIME=10:00\n")
    result = run(tmp_path, "export INSTALL_DEFAULT_EMAIL=user INSTALL_DEFAULT_PASSWORD='' CONTEXT7_API_KEY=key\n"
                 + prefix + '\necho "$INSTALL_DEFAULT_EMAIL/$INSTALL_DEFAULT_PASSWORD/$CONTEXT7_API_KEY/$ALERT_SEND_TIME"')
    assert "user//key/10:00" in result.stdout
