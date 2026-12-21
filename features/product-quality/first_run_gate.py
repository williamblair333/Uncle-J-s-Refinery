#!/usr/bin/env python3
"""First-run gate: prove a project installs and does its core job on a clean machine.

Reads the `verify:` block from a project's PRODUCT.md, runs the documented install
steps and the core task inside a throwaway container, and asserts observable side
effects. Exit codes alone never pass: a CLI that catches an exception, prints a
friendly message and exits 0 is the failure this gate exists to catch.

Usage:
    first_run_gate.py [PROJECT_DIR] [--json] [--keep]

Exit status: 0 pass, 1 fail, 2 could not run (treated as a block by the hooks).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import yaml
except ImportError:  # a clean machine (the CI job image) may not have PyYAML: use the stdlib subset below
    yaml = None

DEFAULT_IMAGE = "debian:bookworm-slim"
REPORT_DIR = ".first-run-gate"
STATE_PASS, STATE_FAIL, STATE_BLOCKED = "pass", "fail", "blocked"


class GateError(Exception):
    """Gate could not run. Not a pass and not a code failure."""


def run(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _scalar(text: str):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if text in ("true", "false"):
        return text == "true"
    if text in ("", "null", "~"):
        return None
    if text[0] in "[{&*!|>%@`":
        raise ValueError(f"unsupported without PyYAML: {text[:40]!r}")
    return text


def _split_pair(text: str):
    key, sep, value = text.partition(": ")
    if not sep and text.endswith(":"):
        key, sep, value = text[:-1], ":", ""
    if not sep or not re.fullmatch(r"[A-Za-z_][\w-]*", key):
        return None
    return key, value


def simple_yaml(block: str):
    """The YAML a verify block uses, without PyYAML: nested mappings, lists of scalars, and list items that are
    one-key mappings. Anything else (flow style, anchors, multi-line strings, quotes with ': ') raises
    ValueError, so the gate says BLOCKED instead of guessing."""
    lines = []
    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ValueError("tab indentation")
        if " #" in raw and raw.count('"') + raw.count("'") == 0:
            raw = raw.split(" #", 1)[0].rstrip()
        lines.append((len(raw) - len(raw.lstrip(" ")), raw.strip()))

    def parse(i: int, indent: int):
        if i >= len(lines) or lines[i][0] != indent:
            raise ValueError(f"unexpected indentation near {lines[i][1][:40]!r}" if i < len(lines) else "empty")
        if lines[i][1].startswith("- ") or lines[i][1] == "-":
            out = []
            while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
                item = lines[i][1][1:].strip()
                pair = _split_pair(item)
                out.append({pair[0]: _scalar(pair[1])} if pair else _scalar(item))
                i += 1
                if i < len(lines) and lines[i][0] > indent:
                    raise ValueError("nested list items are unsupported without PyYAML")
            return out, i
        out = {}
        while i < len(lines) and lines[i][0] == indent:
            pair = _split_pair(lines[i][1])
            if pair is None:
                raise ValueError(f"expected 'key: value' near {lines[i][1][:40]!r}")
            key, value = pair
            i += 1
            if value.strip():
                out[key] = _scalar(value)
            elif i < len(lines) and lines[i][0] > indent:
                out[key], i = parse(i, lines[i][0])
            elif i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
                out[key], i = parse(i, indent)
            else:
                out[key] = None
        return out, i

    if not lines:
        return None
    data, end = parse(0, lines[0][0])
    if end != len(lines):
        raise ValueError(f"unexpected line {lines[end][1][:40]!r}")
    return data


def load_verify(project: Path) -> dict:
    product = project / "PRODUCT.md"
    if not product.exists():
        raise GateError("no PRODUCT.md — write one with the product-brief skill")
    text = product.read_text(encoding="utf-8", errors="replace")
    for block in re.findall(r"```ya?ml\n(.*?)```", text, re.S):
        try:
            data = yaml.safe_load(block) if yaml is not None else simple_yaml(block)
        except (ValueError, *((yaml.YAMLError,) if yaml is not None else ())) as exc:
            raise GateError(f"PRODUCT.md yaml block does not parse: {exc}") from exc
        if isinstance(data, dict) and "verify" in data:
            return data["verify"] or {}
    raise GateError("PRODUCT.md has no ```yaml block containing a `verify:` key")


def validate(verify: dict) -> tuple[list[str], str, list[dict], int | None]:
    install = verify.get("install") or []
    core = verify.get("run")
    expect = verify.get("expect") or []
    if not core:
        raise GateError("verify.run is required — name the core task command")
    if not isinstance(install, list) or not all(isinstance(s, str) for s in install):
        raise GateError("verify.install must be a list of shell commands")

    normalized: list[dict] = []
    for item in expect:
        if not isinstance(item, dict) or len(item) != 1:
            raise GateError(f"each verify.expect entry is a single key: {item!r}")
        (kind, value), = item.items()
        if kind not in {"file", "stdout_contains", "stderr_contains", "exit_code"}:
            raise GateError(f"unsupported expectation: {kind}")
        normalized.append({"kind": kind, "value": value})

    observable = [e for e in normalized if e["kind"] != "exit_code"]
    if not observable:
        raise GateError(
            "verify.expect needs at least one observable proof (file / stdout_contains). "
            "exit_code alone cannot distinguish success from a handled error that exits 0"
        )

    # The proof must come from the program, not from the test. `run: cmd; echo done`
    # with `expect: stdout_contains: done` passes while the program fails — the exact
    # false green this gate exists to catch, one level up.
    echoed = " ".join(re.findall(r"\b(?:echo|printf)\b([^;|&]*)", core))
    for item in normalized:
        if item["kind"] in {"stdout_contains", "stderr_contains"} and str(item["value"]) in echoed:
            raise GateError(
                f"verify.run echoes the expected string {item['value']!r} itself — "
                "that expectation would prove the echo ran, not the project. "
                "Assert on output the program produces."
            )
    return install, core, normalized, verify.get("time_target_seconds")


def find_readme(project: Path) -> Path | None:
    """Any casing counts. `Readme.md` is a README to a human, so it is one here —
    matching only the shouty spelling filed a real project as undocumented."""
    for entry in sorted(project.iterdir()) if project.is_dir() else []:
        if entry.is_file() and entry.name.lower() in {"readme.md", "readme", "readme.rst", "readme.txt"}:
            return entry
    return None


def docs_drift(project: Path, install: list[str]) -> list[str]:
    """Install steps must appear in the README a stranger would actually read."""
    readme = find_readme(project)
    if readme is None:
        return []
    text = readme.read_text(encoding="utf-8", errors="replace")
    return [step for step in install if step.strip() not in text]


def docker_available() -> None:
    if shutil.which("docker") is None:
        raise GateError("docker not found — gate cannot run on this host")
    probe = run(["docker", "info"], timeout=60)
    if probe.returncode != 0:
        raise GateError(f"docker not usable: {probe.stderr.strip()[:200]}")


def ensure_image(image: str) -> float:
    """Pull separately so cold-pull time is visible but not charged to the user."""
    if run(["docker", "image", "inspect", image], timeout=60).returncode == 0:
        return 0.0
    start = time.monotonic()
    pull = run(["docker", "pull", image], timeout=900)
    if pull.returncode != 0:
        raise GateError(f"cannot pull {image}: {pull.stderr.strip()[:200]}")
    return round(time.monotonic() - start, 1)


EXCLUDES = (
    ".git",
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    REPORT_DIR,
)


def git_file_list(project: Path) -> bytes | None:
    """NUL-separated paths a fresh clone would have, plus untracked-but-not-ignored files.

    Untracked files stay in so a brief can be gated before it is committed. Ignored
    files drop out: a fresh clone does not have them, and walking them can fail
    outright — a root-owned Docker volume under an ignored `docker-data/` BLOCKED the
    whole gate on a permission error. Tracked paths deleted from the working tree are
    skipped, or tar would fail on them. None when `project` is not a git work tree;
    the caller then walks the directory as before.
    """
    try:
        listed = subprocess.run(
            ["git", "-C", str(project), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if listed.returncode != 0:
        return None
    paths = sorted({p for p in listed.stdout.split(b"\0") if p})
    kept = [p for p in paths if os.path.lexists(project / os.fsdecode(p))]
    return b"\0".join(kept) + b"\0" if kept else None


def copy_project(project: Path, cid: str) -> tuple[str | None, str]:
    """Stream a filtered tar into the container. Returns (error string or None, copy mode)."""
    files = git_file_list(project)
    mode = "git-files" if files is not None else "directory-walk"
    tar_cmd = ["tar", "-cf", "-"]
    for pattern in EXCLUDES:
        tar_cmd += ["--exclude", pattern]
    tar_cmd += ["-C", str(project)]
    list_file = None
    if files is not None:
        # A file, not tar's stdin: tar's stdout feeds `docker cp`, so writing a large
        # list to its stdin from this thread could deadlock on a full pipe.
        list_file = tempfile.NamedTemporaryFile(prefix="first-run-gate-", suffix=".lst", delete=False)
        list_file.write(files)
        list_file.close()
        tar_cmd += ["--null", "-T", list_file.name]
    else:
        tar_cmd += ["."]
    try:
        return _stream_tar(tar_cmd, cid), mode
    finally:
        if list_file is not None:
            os.unlink(list_file.name)


def _stream_tar(tar_cmd: list[str], cid: str) -> str | None:
    try:
        with subprocess.Popen(tar_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as tar:
            loaded = subprocess.run(
                ["docker", "cp", "-", f"{cid}:/work"],
                stdin=tar.stdout,
                capture_output=True,
                text=True,
                timeout=600,
            )
            if tar.stdout:
                tar.stdout.close()
            tar_err = tar.stderr.read().decode(errors="replace") if tar.stderr else ""
    except (OSError, subprocess.SubprocessError) as exc:
        return f"copy into container failed: {exc}"
    if loaded.returncode != 0:
        return f"copy into container failed: {loaded.stderr.strip()[:200]}"
    if tar.returncode not in (0, None):
        return f"could not archive the project: {tar_err.strip()[:200]}"
    return None


def throwaway_refusal(environ: dict | None = None, dockerenv: Path = Path("/.dockerenv")) -> str | None:
    """--here runs the brief's install steps (often apt-get as root) on THIS machine.

    Only a throwaway CI container qualifies: all three signals must be present."""
    environ = os.environ if environ is None else environ
    if environ.get("FIRST_RUN_GATE_THROWAWAY") != "1":
        return "--here needs FIRST_RUN_GATE_THROWAWAY=1 (set only in a CI job container)"
    if environ.get("CI") != "true":
        return "--here runs only in CI (CI=true)"
    if not dockerenv.exists():
        return "--here runs only inside a container (/.dockerenv missing)"
    return None


def os_release() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.partition("=")[2].strip().strip('"')
    except OSError:
        pass
    return "unknown"


def extract_head(project: Path, dest: Path) -> None:
    """A fresh-clone copy: the committed tree only, so local junk and secrets can't help the run."""
    archive = subprocess.run(["git", "-C", str(project), "archive", "--format=tar", "HEAD"],
                             capture_output=True, timeout=300)
    if archive.returncode != 0:
        raise GateError(f"git archive failed: {archive.stderr.decode(errors='replace').strip()[:200]}")
    unpacked = subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout,
                              capture_output=True, timeout=300)
    if unpacked.returncode != 0:
        raise GateError("could not unpack the project copy")


def gate(project: Path, keep: bool = False, here: bool = False) -> dict:
    verify = load_verify(project)
    install, core, expect, target = validate(verify)
    image = verify.get("image", DEFAULT_IMAGE)
    network = verify.get("network", "required")
    if network not in {"required", "none"}:
        raise GateError("verify.network must be 'required' or 'none'")
    if here:
        refusal = throwaway_refusal()
        if refusal:
            raise GateError(refusal)
        return gate_here(project, verify, install, core, expect, target, image)

    docker_available()
    pull_seconds = ensure_image(image)

    head = run(["git", "-C", str(project), "rev-parse", "HEAD"], timeout=30)
    report: dict = {
        "project": str(project),
        "image": image,
        "network": network,
        "git_head": head.stdout.strip() if head.returncode == 0 else None,
        "image_pull_seconds": pull_seconds,
        "stages": [],
        "failures": [],
        "warnings": [],
        "state": STATE_FAIL,
    }

    # Drift is a failure unless the brief declares WHY it runs a different path —
    # e.g. the documented path is `docker compose`, which cannot nest inside the
    # gate's own container. The reason is required and is printed in the report,
    # so an exception is disclosed rather than silent.
    install_note = verify.get("install_note")
    drift = docs_drift(project, install)
    for step in drift:
        if install_note:
            report["warnings"].append(
                {
                    "kind": "docs_drift_declared",
                    "detail": f"not the documented step ({step}) — declared reason: {install_note}",
                }
            )
        else:
            report["failures"].append(
                {"kind": "docs_drift", "detail": f"install step is not in the README: {step}"}
            )

    args = ["docker", "run", "-d", "--rm"]
    if network == "none":
        args += ["--network", "none"]
    args += ["-w", "/work", image, "sleep", "1800"]
    started = run(args, timeout=120)
    if started.returncode != 0:
        raise GateError(f"container did not start: {started.stderr.strip()[:200]}")
    cid = started.stdout.strip()

    def exec_in(command: str, timeout: int = 900) -> subprocess.CompletedProcess:
        return run(["docker", "exec", cid, "sh", "-lc", command], timeout=timeout)

    try:
        # Copy the source in rather than mounting: the container must not be able to
        # write back into the working tree, and a mount would hide missing files that
        # a real user's fresh clone would not have. Secrets and build junk are excluded
        # — a project that needs real credentials to show its core job must ship a
        # documented stub mode instead.
        copy_failure, report["copy_mode"] = copy_project(project, cid)
        if copy_failure:
            raise GateError(copy_failure)
        return run_stages(report, install, core, expect, target, exec_in)
    finally:
        if keep:
            report["container"] = cid
        else:
            run(["docker", "rm", "-f", cid], timeout=120)


def gate_here(project: Path, verify: dict, install, core, expect, target, image: str) -> dict:
    """The same install / core task / expect checks, run in this throwaway container on a git-archive copy."""
    head = run(["git", "-C", str(project), "rev-parse", "HEAD"], timeout=30)
    ran_on = os_release()
    report: dict = {
        "project": str(project),
        "image": image,
        "mode": "here",
        "ran_on": ran_on,
        "network": verify.get("network", "required"),
        "git_head": head.stdout.strip() if head.returncode == 0 else None,
        "stages": [],
        "failures": [],
        "warnings": [],
        "state": STATE_FAIL,
    }
    for step in docs_drift(project, install):
        if verify.get("install_note"):
            report["warnings"].append({"kind": "docs_drift_declared",
                                       "detail": f"not the documented step ({step}) — declared reason: "
                                                 f"{verify['install_note']}"})
        else:
            report["failures"].append({"kind": "docs_drift",
                                       "detail": f"install step is not in the README: {step}"})
    # Disclosed, not hidden: the job's image is not the brief's, and network=none isn't enforced here.
    report["warnings"].append({"kind": "image_differs",
                               "detail": f"ran in the CI job container ({ran_on}), not {image}"})
    with tempfile.TemporaryDirectory(prefix="first-run-gate-") as work:
        extract_head(project, Path(work))

        def exec_in(command: str, timeout: int = 900) -> subprocess.CompletedProcess:
            return subprocess.run(["sh", "-lc", command], cwd=work, capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL)

        return run_stages(report, install, core, expect, target, exec_in)


def run_stages(report: dict, install, core, expect, target, exec_in) -> dict:
    """Install steps, the core task and its expectations, through exec_in (docker exec or a local shell)."""
    if True:  # keeps the moved block's indentation; one level, no logic
        for step in install:
            stage_start = time.monotonic()
            result = exec_in(step)
            report["stages"].append(
                {
                    "stage": "install",
                    "command": step,
                    "seconds": round(time.monotonic() - stage_start, 1),
                    "exit_code": result.returncode,
                }
            )
            if result.returncode != 0:
                report["failures"].append(
                    {
                        "kind": "install_failed",
                        "detail": f"`{step}` exited {result.returncode}",
                        "stderr": result.stderr.strip()[-800:],
                    }
                )
                return finish(report, target)

        core_start = time.monotonic()
        core_result = exec_in(core)
        core_seconds = round(time.monotonic() - core_start, 1)
        report["stages"].append(
            {
                "stage": "core_task",
                "command": core,
                "seconds": core_seconds,
                "exit_code": core_result.returncode,
            }
        )
        report["core_stdout_tail"] = core_result.stdout.strip()[-800:]
        report["core_stderr_tail"] = core_result.stderr.strip()[-800:]

        for item in expect:
            kind, value = item["kind"], item["value"]
            if kind == "exit_code":
                if core_result.returncode != value:
                    report["failures"].append(
                        {"kind": "exit_code", "detail": f"expected {value}, got {core_result.returncode}"}
                    )
            elif kind == "stdout_contains":
                if str(value) not in core_result.stdout:
                    report["failures"].append(
                        {"kind": "stdout_contains", "detail": f"stdout does not contain {value!r}"}
                    )
            elif kind == "stderr_contains":
                if str(value) not in core_result.stderr:
                    report["failures"].append(
                        {"kind": "stderr_contains", "detail": f"stderr does not contain {value!r}"}
                    )
            elif kind == "file":
                probe = exec_in(f"test -s '{value}'", timeout=60)
                if probe.returncode != 0:
                    report["failures"].append(
                        {"kind": "file", "detail": f"{value} missing or empty after the core task"}
                    )

        report["time_to_first_result_seconds"] = round(
            sum(s["seconds"] for s in report["stages"]), 1
        )
        return finish(report, target)


def finish(report: dict, target: int | None) -> dict:
    ttfr = report.get("time_to_first_result_seconds")
    if ttfr is None:
        report["time_to_first_result_seconds"] = round(
            sum(s["seconds"] for s in report["stages"]), 1
        )
        ttfr = report["time_to_first_result_seconds"]
    if target and ttfr > target:
        # Warns, never blocks: slow is a product problem, broken is a gate problem.
        report["warnings"].append(
            {"kind": "time_target", "detail": f"{ttfr}s exceeds target {target}s"}
        )
    report["state"] = STATE_PASS if not report["failures"] else STATE_FAIL
    return report


def write_report(project: Path, report: dict) -> Path:
    out_dir = project / REPORT_DIR
    out_dir.mkdir(exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        f"# First-run gate — {report['state'].upper()}",
        "",
        f"- project: `{report['project']}`",
        f"- image: `{report.get('image', '?')}` (network: {report.get('network', '?')})",
        f"- time to first result: {report.get('time_to_first_result_seconds', '?')}s"
        f" (image pull {report.get('image_pull_seconds', 0)}s, excluded)",
        f"- copy mode: {report.get('copy_mode', '?')}",
        "",
    ]
    if report.get("reason"):
        lines += ["## Blocked", "", report["reason"], ""]
    if report["failures"]:
        lines += ["## Failures", ""]
        lines += [f"- **{f['kind']}** — {f['detail']}" for f in report["failures"]] + [""]
    if report["warnings"]:
        lines += ["## Warnings", ""]
        lines += [f"- {w['kind']} — {w['detail']}" for w in report["warnings"]] + [""]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return out_dir / "report.json"


# One file per user: with a shared name, whoever ran --check first locked every other account out (q145, 2026-12-21).
CHECK_OUTPUT = Path(f"/tmp/first-run-gate-check-{getattr(os, 'getuid', lambda: 0)()}.json")


def check_brief(project: Path, as_json: bool = False) -> int:
    """Validate a brief without Docker: parse, validate, and report drift.

    This is the half of the gate that answers "is this brief runnable at all",
    which is worth knowing before paying for a container — and is what the gate
    itself is verified on, since it cannot run Docker inside Docker.
    """
    result: dict = {"project": str(project), "checks": []}
    try:
        verify = load_verify(project)
        install, core, expect, target = validate(verify)
    except GateError as exc:
        result["state"] = STATE_BLOCKED
        result["reason"] = str(exc)
        CHECK_OUTPUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2) if as_json else f"BRIEF NOT RUNNABLE — {exc}")
        return 2

    result["checks"].append({"verify_block": "parsed"})
    result["checks"].append({"core_task": core})
    result["checks"].append(
        {"observable_expectations": len([e for e in expect if e["kind"] != "exit_code"])}
    )
    drift = docs_drift(project, install)
    if drift:
        result["checks"].append({"docs_drift": drift})
    result["time_target_seconds"] = target
    result["state"] = STATE_FAIL if drift else STATE_PASS
    CHECK_OUTPUT.write_text(json.dumps(result, indent=2), encoding="utf-8")

    if as_json:
        print(json.dumps(result, indent=2))
    elif drift:
        print("brief is NOT runnable as documented — install steps missing from the README:")
        for step in drift:
            print(f"  - {step}")
    else:
        print(f"brief is runnable — core task: {core}")
    return 0 if result["state"] == STATE_PASS else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", default=".", help="project directory")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--keep", action="store_true", help="leave the container running")
    parser.add_argument(
        "--here",
        action="store_true",
        help="run in this throwaway CI container instead of starting one (refuses elsewhere)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the brief's verify block without running containers",
    )
    args = parser.parse_args()

    project = Path(args.project).resolve()
    if args.check:
        return check_brief(project, as_json=args.json)
    try:
        report = gate(project, keep=args.keep, here=args.here)
    except GateError as exc:
        blocked = {"project": str(project), "state": STATE_BLOCKED, "reason": str(exc)}
        if args.json:
            print(json.dumps(blocked, indent=2))
        else:
            print(f"BLOCKED — {exc}", file=sys.stderr)
        if (project / "PRODUCT.md").exists():
            write_report(project, {**blocked, "failures": [], "warnings": [], "stages": []})
        return 2

    path = write_report(project, report)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['state'].upper()} — report: {path}")
        for failure in report["failures"]:
            print(f"  FAIL {failure['kind']}: {failure['detail']}")
        for warning in report["warnings"]:
            print(f"  WARN {warning['kind']}: {warning['detail']}")
    return 0 if report["state"] == STATE_PASS else 1


if __name__ == "__main__":
    sys.exit(main())
