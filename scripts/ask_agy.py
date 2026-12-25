#!/usr/bin/env python3
"""Run one Antigravity CLI (agy) prompt headless and report honestly whether it worked.

Usage:
  ask_agy.py [--cwd DIR] [--edits] [--timeout SECONDS] [--model M] PROMPT
  ask_agy.py --prompt-file FILE ...

Prints the response on stdout and exits 0 only when the turn really succeeded. Exits 1
with a JSON summary on stderr when it did not. agy itself reports status SUCCESS and
exit 0 in all of these cases, which is why this wrapper exists:

- a command matched a deny rule: a tool step ends in ERROR, the model often still
  answers "DONE", and `denied_actions` in the result is empty;
- a command was on no list: print mode soft-denies it (`denied_actions` is set) and the
  response is empty; `denied` names the command (agy's own entry says only "RunCommand");
- the response is empty or the status is not SUCCESS.

Shell access is governed by features/antigravity/permissions.json (read-only allow list),
applied with features/antigravity/apply_permissions.py. `--edits` adds
`--mode accept-edits` so the agent may write files inside --cwd.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
# Soft cap for agy and what it starts. The kernel counts all of this user's tasks against it, so a
# runaway agy stops here, well below the terminal's 57k limit whose exhaustion aborts Claude Code.
AGY_MAX_USER_TASKS = 8192
# python3, find, sed, jq... run through sandbox-run when agy reaches for them (see _shim)
SHIMS = _REPO / "features" / "antigravity" / "shims"
# Every job starts in an empty root: deny rules don't stop `cat` (features/antigravity/agy-jail)
JAIL = _REPO / "features" / "antigravity" / "agy-jail"
PERMISSIONS = _REPO / "features" / "antigravity" / "permissions.json"
_LOGIN_HINT = "jobs have their own agy login, separate from the keyring one: run `just agy-login`"

# A failed lookup agy then worked around (a guessed path, a wrong MCP argument) does not fail
# the job; a failed command, edit or write does, since the response may claim it worked.
READ_TOOLS = {"read_file", "view_file", "list_dir", "grep_search", "find_by_name", "call_mcp_tool"}
_DENY_ERROR = re.compile(r"permission denied|deny rule|permission check failed", re.I)
# agy reports status SUCCESS with this refusal as the response
_FILTER_REFUSAL = re.compile(r"blocked by Gemini\S* filters", re.I)
# agy's own line, at the start of the step output (after its Created/Completed At header), so a
# `cat` or diff of code quoting the message doesn't match (agy review of the first version, 11-29).
_SANDBOX_ERROR = re.compile(r"\A(?:[A-Z][a-z]+ At: [^\n]*\n)*Command failed to run: (sandbox configuration error: [^\n]{0,160})")


def _sync_policy() -> None:
    """Refresh agy's trimmed copy of CLAUDE.md when its content differs (install_rules.sync_policy)."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "install_rules", _REPO / "features" / "antigravity" / "install_rules.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.sync_policy()
    except Exception as e:  # a stale policy copy must never stop a job
        print(f"ask_agy: policy copy not refreshed: {e}", file=sys.stderr)


def fatal_tool_error(err: dict) -> bool:
    return err.get("tool") not in READ_TOOLS or bool(_DENY_ERROR.search(err.get("message") or ""))


def agy_env() -> dict:
    """agy's environment: the shims first on PATH, so habitual commands run sandboxed."""
    env = dict(os.environ)
    env.pop("AGY_SURFACE_CLEAR", None)
    env.pop("AGY_JOB_READONLY", None)
    env["PATH"] = f"{SHIMS}{os.pathsep}{env.get('PATH', '')}"
    return env


def _worktree_root(cwd: str = None) -> str:
    """Realpath of the job's git worktree root (or cwd if not in a git repo)."""
    where = cwd or os.getcwd()
    try:
        top = subprocess.run(["git", "-C", where, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=10).stdout.rstrip("\n")
    except (OSError, subprocess.TimeoutExpired):
        top = ""
    return os.path.realpath(top or where)


def scratch_dir(cwd: str = None) -> Path:
    """The host folder a jailed job keeps throwaway files in: ~/.cache/agy-scratch/<repo name>-<hash>.
    The hash of the repo's full path keeps two repos with the same name apart."""
    top = _worktree_root(cwd)
    tag = hashlib.sha256(top.encode()).hexdigest()[:8]
    return Path.home() / ".cache" / "agy-scratch" / f"{Path(top).name}-{tag}"


def jailed(cmd: list, cwd: str = None) -> list | None:
    """cmd inside features/antigravity/agy-jail; None when the jail can't run here."""
    if os.name != "posix":
        return cmd
    if not (shutil.which("bwrap") and JAIL.is_file()):
        return None
    return [str(JAIL), cwd or os.getcwd(), *cmd]


def capped(cmd: list) -> list:
    """cmd under the task cap. A shell, not preexec_fn: Python documents that as unsafe with
    threads, this module is imported by long-lived programs, and a child stuck between fork and
    exec would hang the caller before any timeout starts."""
    if os.name != "posix":
        return cmd
    return ["/bin/bash", "-c", 'ulimit -S -u "$0" 2>/dev/null; exec "$@"', str(AGY_MAX_USER_TASKS), *cmd]


def describe_denied(action: dict, step: dict = None) -> str:
    """'RunCommand: touch x' from a denied_actions entry and the tool step it denied."""
    name = action.get("display_name") or action.get("action")
    if not step:
        return name
    params = (step.get("tool_info") or {}).get("parameters") or {}
    what = params.get("CommandLine") or (
        json.dumps(params, separators=(",", ":")) if params else step.get("tool_name"))
    return f"{name}: {what}" if what else name


# absolute paths only: a path starts the line or follows whitespace, a quote or '='
# (so the '/foo.py' inside 'scripts/foo.py' is not one)
_PATH_RE = re.compile(r"(?:^|(?<=[\s'\"=]))(?:~|/)[^\s'\"`<>|;,)]+")
# .env files (stack.env, .env) but not .venv; the words themselves; env dumps
_SECRET_RE = re.compile(
    r"\.env\b|\bsecrets?\b|\btokens?\b|credential|password|api[_-]?key|private[_-]?key|\bprintenv\b|\benviron\b",
    re.I,
)


def _is_outside_opt_proj(inp: str) -> bool:
    # The jobs' scratch root is inside the walls too: the jail binds it and apply_permissions allows it.
    scratch = os.path.realpath(Path.home() / ".cache" / "agy-scratch")
    for m in _PATH_RE.findall(inp):
        m = m.rstrip(".?!:\"'")
        norm = os.path.normpath(m)
        if norm == "/opt/proj" or norm.startswith("/opt/proj/") or norm.startswith(scratch + "/"):
            continue
        return True
    return False


def _is_secret_like(inp: str) -> bool:
    return bool(_SECRET_RE.search(inp))


_ALLOWED_ALTERNATIVES = {
    "git grep": "grep -rn or rg",
}


def _is_command_denied(cmd_spec: str, inp: str) -> bool:
    suggested = f"command({cmd_spec})"
    cmd_prefix = f"command({cmd_spec} "
    inp_words = inp.strip().split()
    try:
        if PERMISSIONS.is_file():
            data = json.loads(PERMISSIONS.read_text(encoding="utf-8"))
            for rule in data.get("deny", []):
                if rule == suggested or rule.startswith(cmd_prefix):
                    return True
                if rule.startswith("command(") and rule.endswith(")"):
                    denied_words = rule[len("command("):-1].strip().split()
                    if len(inp_words) >= len(denied_words) and inp_words[:len(denied_words)] == denied_words:
                        return True
    except Exception:
        pass
    return False


# Launchers that run whatever they are handed: allowing one makes the allow list meaningless.
_LAUNCHERS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "env", "eval", "exec", "source", ".",
              "bats"}  # bats runs arbitrary bash from the .bats file


# Wrapper prefixes that don't decide the real command: (value_opts, flag_opts, attached_prefixes, positional_args).
_WRAPPERS = {
    "nice": ({"-n", "--adjustment"}, set(), ("-n", "--adjustment="), 0),
    "ionice": ({"-c", "-n", "--class", "--classdata"}, {"-t", "--ignore"}, ("-c", "-n", "--class=", "--classdata="), 0),
    "timeout": (
        {"-s", "-k", "--signal", "--kill-after"},
        {"--foreground", "--preserve-status", "-v", "--verbose"},
        ("-s", "-k", "--signal=", "--kill-after="),
        1,
    ),
    "stdbuf": ({"-o", "-e", "-i", "--output", "--error", "--input"}, set(), ("-o", "-e", "-i", "--output=", "--error=", "--input="), 0),
}
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _split_words(inp: str) -> list[str]:
    try:
        return shlex.split(inp)
    except ValueError:  # unbalanced quotes: the plain split is still a fair guess
        return inp.split()


def _first_word(inp: str) -> str:
    words = _split_words(inp)
    return words[0] if words else ""


def _unwrap_command(inp: str) -> list[str]:
    """Strip leading NAME=value assignments and priority/timeout/stdio wrappers."""
    words = _split_words(inp)
    i = 0
    while i < len(words):
        w = words[i]
        if _ENV_ASSIGN_RE.match(w):
            i += 1
            continue
        prog = os.path.basename(w)
        spec = _WRAPPERS.get(prog)
        if not spec:
            break
        value_opts, flag_opts, attached_prefixes, positional_args = spec
        i += 1
        while i < len(words):
            opt = words[i]
            if opt == "--":
                i += 1
                break
            if opt in value_opts:
                i += 2
            elif (
                opt in flag_opts
                or opt.startswith(attached_prefixes)
                or (prog == "nice" and len(opt) > 1 and opt[0] == "-" and opt[1:].isdigit())
            ):
                i += 1
            else:
                break
        i += positional_args
    return words[i:]


def _compute_fix(tool: str | None, inp: str | None) -> str:
    if inp and (_is_outside_opt_proj(inp) or _is_secret_like(inp)):
        return "ask William before allowing: outside /opt/proj or secret-like"

    is_command = bool(tool and tool.lower() in ("run_command", "runcommand", "command", "bash", "sh"))
    if is_command and inp:
        words = _unwrap_command(inp)
        if words:
            launcher = os.path.basename(words[0])
            if launcher in _LAUNCHERS:
                return (f"command({launcher}) runs any script, so it stays off the allow list; have the "
                        "project add a just recipe for it and run `just <recipe>` (command(just) is allowed)")
            if words[0] in ("git", "uv", "just") and len(words) >= 2:
                cmd_spec = f"{words[0]} {words[1]}"
            else:
                cmd_spec = words[0]
            if _is_command_denied(cmd_spec, shlex.join(words)):
                alt = _ALLOWED_ALTERNATIVES.get(cmd_spec)
                if alt:
                    return f"command({cmd_spec}) is denied on purpose; use {alt}"
                return f"command({cmd_spec}) is denied on purpose"
            return f'add "command({cmd_spec})" to allow in features/antigravity/permissions.json'

    return f"agy was refused {tool or 'action'}; check features/antigravity/permissions.json"


def _parse_denied_entry(entry) -> tuple[str, str | None]:
    if isinstance(entry, dict):
        tool = entry.get("tool") or entry.get("display_name") or entry.get("action") or ""
        inp = entry.get("input")
        if inp is None and "parameters" in entry:
            params = entry["parameters"] or {}
            inp = params.get("CommandLine") or (json.dumps(params, separators=(",", ":")) if params else None)
        return str(tool), inp
    if isinstance(entry, str):
        if ": " in entry:
            tool, inp = entry.split(": ", 1)
            return tool.strip(), inp.strip() or None
        return entry.strip(), None
    return str(entry), None


def fix_cause(out: dict) -> list[dict]:
    items = []
    for entry in out.get("denied") or []:
        tool, inp = _parse_denied_entry(entry)
        items.append({"tool": tool, "input": inp, "fix": _compute_fix(tool, inp)})
    for err in out.get("tool_errors") or []:
        if _DENY_ERROR.search(err.get("message") or ""):
            tool = err.get("tool")
            inp = err.get("input")
            items.append({"tool": tool, "input": inp, "fix": _compute_fix(tool, inp)})
    return items


_PATHISH = re.compile(r"/|\.\w{1,8}$")
_PATH_KEY = re.compile(r"path|file|target", re.I)


_UNFINISHED = {"ERROR", "ACTIVE", "RUNNING", "PENDING", "WAITING", "CANCELED", "CANCELLED"}  # ACTIVE: seen 11-29
_METADATA_ONLY = {"ls", "stat", "file", "realpath", "readlink", "basename", "dirname", "which", "find", "tree"}


def _read_paths(steps, cwd: str | None, cap: int = 2000) -> list[str]:
    """Files agy read: finished read-tool targets plus paths in run_command lines (cat, sed...).

    The caller checks these (task=review must read the files its brief names): on 11-29 gpt-oss
    "reviewed" a diff it never opened. Paths are absolute, ~ expanded, relative ones resolved
    against cwd. Commands that only look at metadata (ls, stat...) don't count as reads.
    """
    base = cwd or os.getcwd()
    seen = set()
    for s in steps:
        if s.get("state") in _UNFINISHED:
            continue
        name = s.get("tool_name")
        if name in READ_TOOLS:
            seen |= _targets(s, cwd)
        elif name == "run_command":
            line = ((s.get("tool_info") or {}).get("parameters") or {}).get("CommandLine")
            if not isinstance(line, str):
                continue
            try:
                words = shlex.split(line)
            except ValueError:
                words = line.split()
            if not words or os.path.basename(words[0]) in _METADATA_ONLY:
                continue
            for word in words[1:]:
                if word and not word.startswith("-") and _PATHISH.search(word):
                    seen.add(word)
    return sorted({os.path.normpath(os.path.join(base, os.path.expanduser(p))) for p in seen})[:cap]


def _targets(step: dict, cwd: str | None) -> set[str]:
    """The files a tool step names, as absolute paths (relative ones resolved against cwd)."""
    params = ((step or {}).get("tool_info") or {}).get("parameters") or {}
    base = cwd or os.getcwd()
    # Only path-named parameters (TargetFile, AbsolutePath, Path...): file content can contain "/" too.
    return {os.path.normpath(os.path.join(base, v)) for k, v in params.items()
            if _PATH_KEY.search(str(k)) and isinstance(v, str) and v and "\n" not in v
            and len(v) < 500 and _PATHISH.search(v)}


def split_recovered(errors: list, error_steps: list, steps: dict, cwd: str | None) -> tuple[list, list]:
    """(errors still standing, errors a later step fixed).

    An error counts as recovered when a later step of the same tool succeeded on the same file.
    Why: 2026-11-06 a job's first write_file calls failed on relative paths and its retries with
    absolute ones worked; the result said ok: false with every file written. Deny errors never
    count as recovered: a refusal is a rule to fix, not a slip agy got past.
    """
    standing, recovered = [], []
    for err, idx in zip(errors, error_steps):
        mine = steps.get(idx) or {}
        targets = _targets(mine, cwd)
        fixed = targets and not _DENY_ERROR.search(err.get("message") or "") and any(
            isinstance(i, int) and isinstance(idx, int) and i > idx
            and s.get("tool_name") == err.get("tool") and s.get("state") not in (None, "ERROR")
            and targets & _targets(s, cwd)
            for i, s in steps.items())
        (recovered if fixed else standing).append(err)
    return standing, recovered


BACKUPS = _REPO / "state" / "agy-backups"
SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024
SNAPSHOT_MAX_FILES = 500


def _porcelain_entries(raw: bytes):
    """(status, path) for each `git status --porcelain -z` entry. With -z a rename or copy
    is two records, the new path then the old one; the old one is not a status line."""
    recs = raw.split(b"\0")
    i = 0
    while i < len(recs):
        rec = recs[i]
        i += 1
        if len(rec) < 4:
            continue
        status = rec[:2].decode("ascii", "replace")
        if status[0] in "RC" or status[1] in "RC":
            i += 1
        yield status, os.fsdecode(rec[3:])


def snapshot_uncommitted(cwd: str | None, dest: Path,
                         errors: list | None = None) -> list[tuple[Path, Path | None]]:
    """Copy every file with uncommitted changes in cwd's repo to dest, before an edits job.

    11-22: with `git checkout -- HANDOFF.md` denied, agy rewrote the file from HEAD with
    python and erased the caller's uncommitted edit. Deny rules name commands, not
    effects, so this checks the effect: what the job did to work it didn't make.

    A file the caller deleted is saved as (path, None), so a job that recreates it shows.
    Tracked files come first; the SNAPSHOT_MAX_FILES cap applies to untracked ones only.
    One unreadable file is noted in `errors` and skipped, never the whole snapshot."""
    root = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True,
                          timeout=30)
    if root.returncode != 0:
        return []
    top = Path(os.fsdecode(root.stdout.rstrip(b"\r\n")))
    st = subprocess.run(["git", "status", "--porcelain", "-z", "--untracked-files=all"], cwd=top,
                        capture_output=True, timeout=30, check=True)
    entries = sorted(_porcelain_entries(st.stdout), key=lambda e: e[0] == "??")
    saved: list[tuple[Path, Path | None]] = []
    untracked = 0
    for status, rel in entries:
        path = top / rel
        if not path.resolve().is_relative_to(top.resolve()):
            continue
        try:
            if "D" in status and not path.exists() and not path.is_symlink():
                saved.append((path, None))
                continue
            if not path.is_file() or path.is_symlink() or path.stat().st_size > SNAPSHOT_MAX_BYTES:
                continue
            if status == "??":
                if untracked >= SNAPSHOT_MAX_FILES:
                    if errors is not None and "untracked cap" not in str(errors):
                        errors.append(f"untracked cap: only the first {SNAPSHOT_MAX_FILES} untracked files were backed up")
                    continue
                untracked += 1
            backup = dest / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            saved.append((path, backup))
        except OSError as exc:
            if errors is not None:
                errors.append(f"{rel}: {exc}"[:200])
    return saved


def changed_since(saved: list[tuple[Path, Path | None]]) -> list[dict]:
    hits = []
    for path, backup in saved:
        try:
            if backup is None:  # the caller had deleted it
                if path.exists() or path.is_symlink():
                    hits.append({"path": str(path), "backup": None, "note": "deleted before the job; now back"})
                continue
            now = path.read_bytes() if path.exists() else None
            if now != backup.read_bytes():
                hits.append({"path": str(path), "backup": str(backup)})
        except OSError as exc:
            hits.append({"path": str(path), "backup": str(backup), "note": f"could not compare: {exc}"[:200]})
    return hits


def ask(prompt: str, agy_bin: str = None, cwd: str = None, edits: bool = False,
        timeout: int = 300, model: str = None, *, before_launch=None,
        max_tool_steps: int | None = None) -> dict:
    launch_options = {"before_launch": before_launch} if before_launch is not None else {}
    if max_tool_steps is not None:
        launch_options["max_tool_steps"] = max_tool_steps
    if not edits:
        return _ask_through_refusal(prompt, agy_bin, cwd, edits, timeout, model, **launch_options)
    errors: list = []
    try:
        BACKUPS.mkdir(parents=True, exist_ok=True)
        # one folder per job: two jobs in the same second must not share (or delete) backups
        dest = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=BACKUPS))
        saved = snapshot_uncommitted(cwd, dest, errors)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        if "dest" in locals():
            shutil.rmtree(dest, ignore_errors=True)
        out = _ask_through_refusal(prompt, agy_bin, cwd, edits, timeout, model, **launch_options)
        out["snapshot_error"] = str(exc)[:300]
        return out
    out = _ask_through_refusal(prompt, agy_bin, cwd, edits, timeout, model, **launch_options)
    if errors:
        out["snapshot_error"] = "; ".join(errors)[:600]
    hits = changed_since(saved)
    if hits:
        out["overwrote_uncommitted"] = hits
        note = (f"agy changed {len(hits)} file(s) that already had uncommitted changes before the job; "
                "if you didn't ask it to edit them, restore from the backups in overwrote_uncommitted")
        out["warning"] = f"{out['warning']}; {note}" if out.get("warning") else note
    else:
        shutil.rmtree(dest, ignore_errors=True)
    return out


_CARRY_ON = ("That action isn't allowed here and won't be: {denied}. Don't try it again or do the same thing another way. "
             "Carry on without it and give your complete final answer in the form the task asked for. Say what you "
             "couldn't do because of it.")


def _ask_through_refusal(prompt: str, agy_bin, cwd, edits, timeout, model, **launch_options) -> dict:
    """_ask, continued once when a refused action ended the job before it gave its answer.

    agy ends the turn at the first action its rules refuse, so 13 minutes of work came back without a word
    (11-29, 12-25). The same conversation then answers in under a minute. Same jail, same rules.
    """
    started = time.monotonic()
    first = _ask(prompt, agy_bin, cwd, edits, timeout, model, **launch_options)
    left = int(timeout - (time.monotonic() - started))
    if (first.get("ok") or not first.get("denied") or first.get("response") or not first.get("conversation_id")
            or left < 60 or os.environ.get("AGY_RESUME") == "off"):
        return first
    second = _ask(_CARRY_ON.format(denied="; ".join(first["denied"])[:500]), agy_bin, cwd, edits, left, model,
                  conversation=first["conversation_id"], **launch_options)
    if not second.get("ok"):
        first["resume_error"] = str(second.get("error"))[:300]
        return first
    second["resumed_after_denied"] = first["denied"]
    second["commands"] = (first.get("commands", []) + second.get("commands", []))[:30]
    second["read_paths"] = sorted({*first.get("read_paths", []), *second.get("read_paths", [])})
    second["tools"] = {k: first.get("tools", {}).get(k, 0) + second.get("tools", {}).get(k, 0)
                       for k in {**first.get("tools", {}), **second.get("tools", {})}}
    if first.get("fix_cause"):  # still reported and logged: the refusal happened
        second["fix_cause"] = first["fix_cause"] + second.get("fix_cause", [])
    note = "a refused action ended the job; it was continued once without it (see resumed_after_denied)"
    second["warning"] = f"{second['warning']}; {note}" if second.get("warning") else note
    return second


def _run_capped(cmd, cwd, env, deadline, max_tool_steps):
    lines, stderr, seen = [], [], set()
    step_limit_hit = timed_out = False
    with subprocess.Popen(cmd, cwd=cwd, env=env, text=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        def expire():
            nonlocal timed_out
            if child.poll() is None:
                timed_out = True
                child.kill()

        # Drain stderr independently so a full pipe cannot stall stdout.
        reader = threading.Thread(target=lambda: stderr.append(child.stderr.read()))
        watchdog = threading.Timer(deadline, expire)
        watchdog.start()
        try:
            reader.start()
            for line in child.stdout:
                lines.append(line)
                if step_limit_hit:
                    continue
                try:
                    step = json.loads(line).get("step_update") or {}
                except json.JSONDecodeError:
                    continue
                if step.get("step_type") != "tool" or step.get("step_index") is None:
                    continue
                seen.add(step["step_index"])
                if len(seen) > max_tool_steps:
                    step_limit_hit = True
                    child.terminate()
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.kill()
            child.wait()
        finally:
            watchdog.cancel()
            watchdog.join()
            if child.poll() is None:
                child.kill()
            if reader.ident is not None:
                reader.join()
    proc = subprocess.CompletedProcess(cmd, child.returncode, "".join(lines), "".join(stderr))
    return proc, step_limit_hit, timed_out


def _ask(prompt: str, agy_bin: str = None, cwd: str = None, edits: bool = False,
         timeout: int = 300, model: str = None, *, before_launch=None,
        max_tool_steps: int | None = None, conversation: str | None = None) -> dict:
    if cwd and not os.path.isdir(cwd):  # subprocess would raise FileNotFoundError, which reads as a missing agy
        return {"ok": False, "error": "cwd_missing", "detail": f"no such directory: {cwd}"}
    agy = agy_bin or os.environ.get("AGY_BIN") or "agy"
    env = agy_env()
    resolved = shutil.which(agy, path=env["PATH"])
    if not resolved:  # the shell would otherwise report this as exit 127
        return {"ok": False, "error": f"agy not found: {agy}"}
    if edits:  # write_file wants absolute paths; a brief with relative ones failed then recovered (11-06)
        prompt = (f"Your working folder is {os.path.abspath(cwd or os.getcwd())}. "
                  f"Tools that write files need absolute paths inside it.\n\n{prompt}")
    if not agy_bin:  # jailed (below): /tmp is wiped when the job ends, so name a folder that isn't
        scratch = scratch_dir(cwd)
        env["AGY_SCRATCH"] = str(scratch)
        if edits:
            prompt = (f"Save throwaway scripts in /tmp with your file tool and run them there, such as python3 "
                      f"/tmp/check.py. Put notes in {scratch}; it is kept after the job, /tmp is not.\n\n{prompt}")
        else:  # agy_file_guard refuses script files in the scratch folder, with edits too (q124, q203)
            env["AGY_JOB_READONLY"] = "1"
            prompt = (f"This job is read-only: commands can't change the repo. To check something with code, save "
                      f"a script in /tmp with your file tool and run it, such as python3 /tmp/check.py. Put notes "
                      f"in {scratch}; it is kept after the job, /tmp is not.\n\n{prompt}")
    cmd = [resolved, "-p", prompt, "--output-format", "stream-json", "--print-timeout", f"{timeout}s"]
    if edits:
        cmd += ["--mode", "accept-edits"]
    if model:
        cmd += ["--model", model]
    if conversation:
        cmd += ["--conversation", conversation]
    # An explicit agy_bin is a caller's test double; AGY_BIN and the default both get the jail.
    if not agy_bin:
        _sync_policy()
        cmd = jailed(cmd, cwd)
        if cmd is None:  # never fall back to running agy unjailed
            return {"ok": False, "error": "agy_jail_unavailable",
                    "detail": f"needs bubblewrap and {JAIL}; refusing to run agy outside the jail"}
    cmd = capped(cmd)
    clear_file: Path | None = None
    step_limit_hit = process_timed_out = False
    try:
        if edits and not agy_bin:
            tf = tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix="agy-surface-clear-", suffix=".json", delete=False
            )
            try:
                json.dump({"ts": int(time.time()), "root": _worktree_root(cwd), "status": "CALLER-CLEARED"}, tf)
                tf.close()
                os.chmod(tf.name, 0o400)
                clear_file = Path(tf.name)
                env["AGY_SURFACE_CLEAR"] = str(clear_file)
            except Exception:
                tf.close()
                Path(tf.name).unlink(missing_ok=True)
                raise
        if before_launch is not None and (refusal := before_launch()) is not None:
            return refusal
        try:
            if max_tool_steps is not None:
                proc, step_limit_hit, process_timed_out = _run_capped(cmd, cwd, env, timeout + 60, max_tool_steps)
            else:
                # stdin closed: under the delegate MCP server, inherited stdin is the JSON-RPC stream
                proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout + 60,
                                      env=env, stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            return {"ok": False, "error": f"agy not found: {agy}"}
        except subprocess.TimeoutExpired as exc:
            process_timed_out = True
            # TimeoutExpired usually carries bytes even when subprocess.run uses text mode.
            def _text(v):
                return v.decode(errors="replace") if isinstance(v, bytes) else (v or "")
            proc = subprocess.CompletedProcess(cmd, -1, _text(exc.stdout), _text(exc.stderr))
    finally:
        if clear_file is not None:
            clear_file.unlink(missing_ok=True)

    tool_errors, tool_steps, final, error_steps = [], {}, None, []
    response_deltas = []
    tool_by_index = {}
    conversation_id = None
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "init":
            init_payload = event.get("init")
            cid = event.get("conversation_id")
            if not cid and isinstance(init_payload, dict):
                cid = init_payload.get("conversation_id")
            if cid:
                conversation_id = str(cid)
        step = event.get("step_update") or {}
        if isinstance(delta := step.get("text_delta"), str):
            response_deltas.append(delta)
        if step.get("step_type") == "tool":
            s_idx = step.get("step_index")
            tool_steps[s_idx] = step
            t_name = step.get("tool_name") or ""
            if t_name == "call_mcp_tool":
                params = (step.get("tool_info") or {}).get("parameters") or {}
                server = next((v for k, v in params.items() if k.lower() in ("servername", "server", "server_name")), None)
                if not server:
                    info = step.get("tool_info") or {}
                    if isinstance(info, dict):
                        server = next((v for k, v in info.items() if k.lower() in ("servername", "server", "server_name")), None)
                key = f"mcp:{server}" if server else "mcp"
            else:
                key = t_name
            if key:
                tool_by_index[s_idx] = key
        if step.get("step_type") == "tool" and step.get("state") == "ERROR":
            info = step.get("tool_info") or {}
            params = info.get("parameters") or {}
            tool_errors.append({
                "tool": step.get("tool_name"),
                "input": params.get("CommandLine") or (json.dumps(params, separators=(",", ":")) if params else None),
                "message": (info.get("error") or {}).get("message", ""),
            })
            error_steps.append(step.get("step_index"))
        if event.get("event") == "result":
            final = event.get("result") or {}

    tool_counts = {}
    for k in tool_by_index.values():
        tool_counts[k] = tool_counts.get(k, 0) + 1

    tool_errors, recovered = split_recovered(tool_errors, error_steps, tool_steps, cwd)
    # agy's own sandbox failing to start is reported as a DONE step whose output says so; the
    # command never ran (11-29: 23 of 135 commands, all looked like success).
    # Only run_command steps count, so a file that merely quotes the message (a review of this
    # code) doesn't fail the job.
    for s in tool_steps.values():
        output = (s.get("tool_info") or {}).get("output")
        if s.get("tool_name") == "run_command" and isinstance(output, str) and (m := _SANDBOX_ERROR.search(output)):
            tool_errors.append({"tool": "run_command", "message": m.group(1),
                                "input": ((s.get("tool_info") or {}).get("parameters") or {}).get("CommandLine")})
    out = {"ok": False, "response": "", "tool_errors": tool_errors, "denied": [], "tools": tool_counts}
    if recovered:
        out["recovered_errors"] = recovered
    # The commands agy chose to run, for the caller only (delegate.jsonl stays content-free).
    # 11-06: a job ran 10 unrequested commands and no log said which.
    commands = [((s.get("tool_info") or {}).get("parameters") or {}).get("CommandLine")
                for s in tool_steps.values() if s.get("tool_name") == "run_command"]
    if commands := [c[:200] for c in commands if isinstance(c, str) and c][:30]:
        out["commands"] = commands
    if read_paths := _read_paths(tool_steps.values(), cwd):
        out["read_paths"] = read_paths
    if conversation_id:
        out["conversation_id"] = conversation_id
    stderr_tail = (proc.stderr or "").strip()[-600:]
    if "authentication" in (proc.stderr or "").lower():
        out["hint"] = _LOGIN_HINT
    timed_out = "print timeout" in (proc.stderr or "")
    if final is not None:
        out["response"] = (final.get("response") or "").strip()
        # an auto-deny ends the turn, so the denied actions are the last tool steps
        denied, steps = final.get("denied_actions") or [], list(tool_steps.values())
        recent = ([None] * len(denied) + steps)[len(steps):]
        out["denied"] = [describe_denied(a, s) for a, s in zip(denied, recent)]
        out["usage"] = final.get("usage")
    if step_limit_hit or process_timed_out or timed_out:
        out["error"] = (f"agy used more than {max_tool_steps} tool steps; stopped. Ask a narrower question."
                        if step_limit_hit else f"agy did not finish within {timeout + 60}s" if process_timed_out else
                        f"agy hit its print timeout ({timeout}s); the response is partial. "
                        "Split the job into smaller prompts.")
        if partial := out["response"] or "".join(response_deltas).strip():
            out["partial_response"] = partial
        if stderr_tail:
            out["detail"] = stderr_tail
    elif final is None:
        out["error"] = f"no result event (agy exit {proc.returncode}): {stderr_tail[-400:]}"
        if stderr_tail:
            out["detail"] = stderr_tail
    elif _FILTER_REFUSAL.search(out["response"]):
        out["error"] = "blocked by the model's safety filter; nothing was done, rephrase the prompt"
    elif final.get("status") != "SUCCESS":
        out["error"] = f"status {final.get('status')}"
        err = final.get("error")
        if isinstance(err, dict):
            detail = err.get("message") or json.dumps(err)
        elif err:
            detail = str(err).strip()
        else:
            detail = ""
        if not detail:
            detail = stderr_tail
        if not detail and tool_errors:
            detail = tool_errors[-1].get("message") or ""
        if detail:
            out["detail"] = detail
    elif any(fatal_tool_error(e) for e in tool_errors) or (tool_errors and not out["response"]):
        out["error"] = "a tool call failed (deny rule or tool error); the response may claim otherwise"
        if stderr_tail:
            out["detail"] = stderr_tail
    elif out["denied"]:
        out["error"] = "headless mode auto-denied an action not on the allow list"
        if stderr_tail:
            out["detail"] = stderr_tail
    elif not out["response"]:
        out["error"] = "empty response"
        if stderr_tail:
            out["detail"] = stderr_tail
    else:
        out["ok"] = True
        if tool_errors:
            out["warning"] = f"{len(tool_errors)} lookup(s) failed and agy worked around them; fix the cause (see fix_cause) or file it"
        elif recovered:
            out["warning"] = (f"{len(recovered)} tool call(s) failed and a later retry on the same file worked "
                              "(see recovered_errors); check the files")
    if causes := fix_cause(out):
        out["fix_cause"] = causes
    if not agy_bin:
        out["scratch"] = str(scratch)  # where agy's kept files are, for the caller
    return out


def log_denials(out: dict, project: str, path: Path | None = None) -> None:
    causes = out.get("fix_cause") or fix_cause(out)
    if not causes:
        return
    log_env = os.environ.get("AGY_DENIALS_LOG")
    if log_env == "":
        return
    log_path = Path(path) if path is not None else (Path(log_env) if log_env else _REPO / "state" / "agy-denials.jsonl")
    ts = round(time.time(), 1)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            for cause in causes:
                rec = {
                    "ts": ts,
                    "project": project,
                    "tool": cause.get("tool"),
                    "input": cause.get("input"),
                    "fix": cause.get("fix"),
                }
                f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _log(args, out: dict, elapsed: float) -> None:
    log_env = os.environ.get("DELEGATE_LOG")
    if log_env == "":
        return
    log_path = Path(log_env) if log_env else _REPO / "state" / "delegate.jsonl"
    project = os.path.basename(os.path.normpath(args.cwd))
    rec = {"ts": round(time.time(), 1), "backend": "agy", "model": args.model or "agy-default",
           "project": project, "via": "cli", "task": None,
           "seconds": round(elapsed, 1), "ok": bool(out["ok"])}
    if not out.get("ok"):
        rec["error"] = str(out.get("error", ""))[:200]
    if out.get("tools"):
        rec["tools"] = out["tools"]
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--prompt-file")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--edits", action="store_true", help="allow file edits inside --cwd")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--model")
    ap.add_argument("--agy-bin")
    args = ap.parse_args(argv)
    prompt = open(args.prompt_file, encoding="utf-8").read() if args.prompt_file else args.prompt
    if not prompt:
        ap.error("a prompt or --prompt-file is required")
    started = time.time()
    if args.agy_bin:  # through the environment, so a command-line agy still gets the jail
        os.environ["AGY_BIN"] = args.agy_bin
    out = ask(prompt, cwd=args.cwd, edits=args.edits,
              timeout=args.timeout, model=args.model)
    _log(args, out, time.time() - started)
    log_denials(out, os.path.basename(os.path.normpath(args.cwd)))
    if out["ok"]:
        print(out["response"])
        return 0
    print(json.dumps(out, indent=2), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
