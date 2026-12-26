#!/usr/bin/env python3
"""PreToolUse (Bash) hook: run a project's declared preflight checks before matching commands.

Why: a rule written in STANDARDS.md or a memory note is read only when the model remembers to
read it. mtw2 had "forced-events" on paper and still ran a turn-playing test into a papal
election (2026-11-01). A gate turns "before you run X, make sure Y" into a program that runs
every time, in every session, whatever the model remembers.

A project declares gates in <repo>/.claude/preflight.toml:

    [[gate]]
    id = "interrupting-events"   # the STANDARDS.md id it enforces
    match = '(?:^|[;&|(]\\s*)just\\s+qa(?![\\w-])'   # Python regex, searched in the command
    run = "python3 scripts/preflight_interrupts.py"   # exit 0 = go, anything else = deny
    why = "a test that plays turns must not meet a papal election"
    timeout = 60                 # seconds (default 60, capped at 100)

The check runs from the repo root with PREFLIGHT_COMMAND set to the command about to run.
A non-zero exit denies the call, and its output is the reason the model reads.
An optional allowed_prefix regex must fully match the text before every gate match.

Trust: a gate runs shell, so a config counts only when its repo root is listed in
config/preflight-trusted.txt (one absolute path per line, # comments). Clones from the scout
or review/ never run their own preflight.toml. A linked git worktree of a listed repo counts
too: git names the repo (`rev-parse --git-common-dir`), and that repo's own `worktree list`
must include the worktree, so a .git file that merely points at a trusted repo earns nothing.
Paths are compared as found, never resolved: a directory reached through a symlink (itself or
any ancestor) is not trusted, and a worktree must be at exactly the path git lists, so a
registered worktree replaced by a symlink to another checkout earns nothing either.
A worktree with no preflight.toml of its own (the main checkout's is untracked) uses the main
checkout's, once the main repo lists it as a worktree, and its gates run in the worktree, so
they check the worktree's files.

Failure posture (settings entry: `bash <wrapper> || exit 1`, timeout 120; a deny is JSON on
exit 0):
  * no repo, no preflight.toml, an untrusted repo, or not a Bash call: allow, silently.
  * a preflight.toml that can't be parsed: deny every Bash call in that repo with the parse
    error. A broken gate that lets everything through is the failure this exists to stop, and
    the Edit tool still works to fix the file.
  * a check that times out or can't start: deny, saying so.
  * a crash inside this script: exit 1 (shown, never blocking).
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

CONFIG = Path(".claude") / "preflight.toml"
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 100  # the settings entry gives the hook 120 s; the check must finish inside it
MAX_REASON = 4000
STACK = Path(__file__).resolve().parent.parent
LOG = Path(os.environ.get("UJ_HOOK_LOG") or STACK / "state" / "hook-blocks.log")
TRUSTED = STACK / "config" / "preflight-trusted.txt"


def _git(args: list[str], cwd: Path) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def symlink_free(path: str) -> Path | None:
    """`path` made absolute with `.` and `..` applied, or None if it or any ancestor is a
    symlink. Walks the path as written, before anything resolves it."""
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    cur = "/"
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":  # every prefix so far is a real directory, so this is its real parent
            cur = os.path.dirname(cur)
            continue
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None
    return Path(cur)


def main_checkout(root: Path) -> Path | None:
    """The main working tree of the repository that `root` (a linked worktree, `.git` is a
    file) belongs to, as git reports it. Unverified: see is_trusted."""
    if not (root / ".git").is_file():
        return None
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    if not common:
        return None
    common_dir = Path(common).resolve()
    if common_dir.name != ".git":  # a bare repository has no main checkout to trust
        return None
    return common_dir.parent


def find_config(cwd: str) -> tuple[Path, Path] | None:
    """(config, root): the nearest .claude/preflight.toml from cwd up to the git root (never
    above it) and the root its gates run in. At a linked worktree's root with none of its own,
    the main checkout's config with the worktree as root, if the main repo lists the worktree."""
    d = symlink_free(cwd)
    if d is None:
        return None
    for p in (d, *d.parents):
        cand = p / CONFIG
        # os.path treats inaccessible candidates like missing paths.
        if os.path.isfile(cand):
            return cand, p
        if os.path.exists(p / ".git"):
            try:
                main = main_checkout(p)
            except OSError:
                return None
            if main is not None and os.path.isfile(main / CONFIG) and registered_worktree(p, main):
                return main / CONFIG, p
            return None
    return None


def is_trusted(root: Path, trusted: set[Path]) -> bool:
    """`root` is listed, or is a linked worktree of a listed repo, confirmed by that repo.
    Exact paths: a root under a symlink, or not at the very path git lists, is not trusted."""
    if symlink_free(str(root)) != root:
        return False
    if root in trusted:
        return True
    main = main_checkout(root)
    return main is not None and main in trusted and registered_worktree(root, main)


def registered_worktree(root: Path, main: Path) -> bool:
    """`main`'s own `git worktree list` names `root`, exactly as written."""
    listed = _git(["worktree", "list", "--porcelain"], main)
    if listed is None:
        return False
    return root in {Path(line[len("worktree "):])
                    for line in listed.splitlines() if line.startswith("worktree ")}


def trusted_roots(path: Path = TRUSTED) -> set[Path]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    roots = set()
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if line:
            roots.add(Path(os.path.expanduser(line)).resolve())
    return roots


def load_gates(config: Path) -> list[dict]:
    """Parse and validate. Raises ValueError with a readable message on any problem."""
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot parse {config}: {exc}") from exc
    gates = data.get("gate", [])
    if not isinstance(gates, list):
        raise ValueError(f"{config}: `gate` must be an array of tables ([[gate]])")
    for i, g in enumerate(gates):
        if not isinstance(g, dict):
            raise ValueError(f"{config}: gate #{i + 1} must be a table")
        for key in ("id", "match", "run"):
            if not isinstance(g.get(key), str) or not g[key].strip():
                raise ValueError(f"{config}: gate #{i + 1} needs a non-empty string `{key}`")
        for key, compiled in (("match", "_re"), ("allowed_prefix", "_prefix_re")):
            if key not in g:
                continue
            if not isinstance(g[key], str):
                raise ValueError(f"{config}: gate {g['id']!r} needs a string `{key}`")
            try:
                g[compiled] = re.compile(g[key])
            except re.error as exc:
                raise ValueError(f"{config}: gate {g['id']!r} has a bad `{key}` regex: {exc}") from exc
        t = g.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
            raise ValueError(f"{config}: gate {g['id']!r} `timeout` must be a positive number")
        g["_timeout"] = min(float(t), MAX_TIMEOUT)
    return gates


def run_gate(gate: dict, root: Path, command: str) -> tuple[bool, str]:
    """(passed, output). A timeout or a check that can't start counts as failed."""
    env = {**os.environ, "PREFLIGHT_COMMAND": command, "PREFLIGHT_GATE": gate["id"]}
    timeout = gate["_timeout"]
    # Its own group, so that everything the check started can be stopped with it. Stopping only the shell leaves
    # the rest running after the refusal, a test suite for example, and a retry starts a second one beside it.
    before = signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # so `finally` runs when the hook is stopped
    proc = None
    try:
        proc = subprocess.Popen(gate["run"], shell=True, cwd=root, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL, start_new_session=True)
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"the check did not finish within {timeout:g} s"
    except OSError as exc:
        return False, f"the check could not start: {exc}"
    finally:
        if proc and proc.returncode is None:  # not collected yet, so the number is still this check's
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait()
        signal.signal(signal.SIGTERM, before)
    out = (stdout + ("\n" + stderr if stderr.strip() else "")).strip()
    return proc.returncode == 0, out or f"(exit {proc.returncode}, no output)"


def deny(reason: str, session: str, what: str) -> None:
    try:
        if LOG.parent.is_dir():
            with LOG.open("a") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} BLOCKED preflight-gate {what} "
                         f"session={session}\n")
    except OSError:
        pass
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason[:MAX_REASON],
    }}))


_DIRECTORY = r"""(?:"([^"]+)"|'([^']+)'|([^\s;&|()'"]+))"""
_CD = re.compile(r"(?:^|[;\n&|(])\s*(?:cd|pushd)[ \t]+(?:--[ \t]+)?" + _DIRECTORY)
_DASH_C = re.compile(r"(?:^|\s)-C[ \t]+" + _DIRECTORY)
_CHAIN_C = re.compile(r"[ \t]+-C[ \t]+" + _DIRECTORY)
_CHAIN_OTHER = re.compile(r"""[ \t]+(?:-c[ \t]+(?:"[^"]*"|'[^']*'|[^\s;&|()]+)|--[A-Za-z][\w-]*(?:=\S+)?|-[A-Za-z])""")


def command_dirs(command: str, cwd: str) -> list[str]:
    """Where the command may run: the session cwd, plus each `cd X` / `pushd X` / `-C X` target,
    so `cd /other/repo && just qa` from another repo still meets that repo's gates."""
    dirs = [cwd]
    for rx in (_CD, _DASH_C):
        for m in rx.finditer(command):
            p = m.group(1) or m.group(2) or os.path.expanduser(m.group(3))
            dirs.append(p if os.path.isabs(p) else os.path.join(cwd, p))
    # q121: git applies several -C options in order (`git -C /base/a -C ../g` lands in /base/g), so each
    # git invocation's -C chain is also resolved step by step. Other global options between them are skipped.
    for g in re.finditer(r"\bgit\b", command):
        pos, base = g.end(), cwd
        while True:
            m = _CHAIN_C.match(command, pos)
            if m is not None:
                p = m.group(1) or m.group(2) or os.path.expanduser(m.group(3))
                base = p if os.path.isabs(p) else os.path.join(base, p)
                dirs.append(base)
                pos = m.end()
                continue
            m = _CHAIN_OTHER.match(command, pos)
            if m is None:
                break
            pos = m.end()
    return dirs


# q120: the one command shape whose target directory is read from text. A directory is absolute or starts with
# ./ or ../ (no ~, no quotes, no CDPATH lookup, no `cd -` / `pushd -N`); push arguments are plain words; nothing
# else may be in the command (no env assignment, no second command, no comment, no redirection).
_PLAIN_DIR = r"(?:/|\.\.?/)[A-Za-z0-9_./-]*"
_SIMPLE_PUSH = re.compile(
    r"[ \t]*(?:(?:cd|pushd)[ \t]+(?P<cd>" + _PLAIN_DIR + r")[ \t]*&&[ \t]*)?"
    r"git(?:[ \t]+-C[ \t]+(?P<c>" + _PLAIN_DIR + r"))?[ \t]+push(?:[ \t]+[A-Za-z0-9_./:@=+^~,-]+)*[ \t]*")


def gated_target(command: str, cwd: str) -> str | None:
    """The directory a push acts in, or None when the text can't prove it (q120); None means the gate applies.

    Only the shape `[cd DIR &&] git [-C DIR] push [plain args]` is read (_SIMPLE_PUSH, the whole command). `&&`, not
    `;`, so a failed cd stops the push. The target must be a real directory reached without symlinks."""
    m = _SIMPLE_PUSH.fullmatch(command)
    if m is None:
        return None
    target = cwd
    for part in (m.group("cd"), m.group("c")):
        if part:
            target = os.path.join(target, part)
    return target if os.path.isdir(target) and symlink_free(target) is not None else None


def pushes_elsewhere(command: str, cwd: str, root: Path) -> bool:
    """True only when git itself puts the push target in a different checkout than `root` (q120).

    git's own discovery (`rev-parse --show-toplevel`) decides, so a nested .claude config, an empty .git directory
    or a submodule boundary reads the way git reads it; the two tops are compared by inode, so a bind mount of
    `root` is `root`. Any doubt (unparsed shape, git error) is False: the gate applies."""
    if any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return False   # an inherited override can point git anywhere, whatever the text says
    target = gated_target(command, cwd)
    if target is None:
        return False
    top = _git(["rev-parse", "--show-toplevel"], Path(target))
    own = _git(["rev-parse", "--show-toplevel"], root)
    if not top or not own:
        return False
    try:
        return not os.path.samefile(top, own)
    except OSError:
        return False


def main(stdin=sys.stdin, trusted: set[Path] | None = None) -> int:
    try:
        data = json.load(stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    session = data.get("session_id") or "unknown"
    if not command:
        return 0
    trusted = trusted_roots() if trusted is None else trusted
    seen: set[tuple[Path, Path]] = set()
    cwd = data.get("cwd") or os.getcwd()
    for d in command_dirs(command, cwd):
        found = find_config(d)
        if found is None or found in seen:
            continue
        seen.add(found)
        config, root = found
        if is_trusted(root, trusted) and check_config(config, root, command, session, cwd):
            return 0
    return 0


def check_config(config: Path, root: Path, command: str, session: str, cwd: str | None = None) -> bool:
    """Run one config's gates in `root` against the command; True when it denied (printed).

    A gate with an allowed_prefix is skipped when the command is a plain push that provably acts on another
    checkout (pushes_elsewhere), so `cd <other repo> && git push` from this repo's session isn't judged on this
    checkout (q120)."""
    try:
        gates = load_gates(config)
    except ValueError as exc:
        deny(f"Preflight config is broken, so no gate in this repo can run:\n{exc}\n\n"
             f"Fix {config} with the Edit tool; every Bash call here is refused until it parses.",
             session, f"config-error={config}")
        return True
    for gate in gates:
        matches = gate["_re"].finditer(command)
        first = next(matches, None)
        if first is None:
            continue
        found = (first, *matches)
        prefix = gate.get("_prefix_re")
        if prefix is not None and any(
            prefix.fullmatch(command, 0, match.start()) is None
            for match in found
        ):
            deny(f"Preflight gate '{gate['id']}' refused this command. "
                 "Run the preceding commands in a separate Bash call so the gate can check "
                 "the checkout as it will be when the gated command runs.",
                 session, f"gate={gate['id']} root={root}")
            return True
        if prefix is not None and cwd is not None and pushes_elsewhere(command, cwd, root):
            continue   # the push provably acts on another checkout; that checkout's own gates judge it
        ok, out = run_gate(gate, root, command)
        if ok:
            continue
        why = f"\nWhy this gate exists: {gate['why']}" if gate.get("why") else ""
        deny(f"Preflight gate '{gate['id']}' ({config}) refused this command.{why}\n\n"
             f"Check output:\n{out}\n\n"
             "Fix what the check reports, then run the command again. Don't reword the command "
             "to slip past the match: the gate is the project's own rule.",
             session, f"gate={gate['id']} root={root}")
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
