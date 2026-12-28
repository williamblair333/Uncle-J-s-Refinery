"""Decide whether a watched Claude session should be replaced, and replace it.

Every fact about a target lives in config/qfwatch.json; this file holds no session-specific
path. The command line has two verbs, because every other entry point was only a way to kill a
window by hand:

  tick         decide what the watcher should do right now, and do it
  check-hook   are the context percentage hook and the backstop wired in this account?

Three rules this file keeps, each learned the hard way:
  - It writes the automatic handoff to auto_handoff_path, never to handoff_path. The
    session's own handoff is hours of work and, for the manager, is not in git.
  - It reads the context sample of ONE session: the id on the command line of the claude
    running in the target's window. Every session of every project writes into that directory,
    so "the newest sample" is somebody else's, and an id kept in a file outlives its session.
  - Only windows named by the target are ever listed, selected or killed.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(os.environ.get("QFWATCH_CONFIG") or ROOT / "config/qfwatch.json")
SESSION_ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
HOOK_MARKERS = ("# refinery:context-pct-statusline", "# refinery:context-pct-prompt",
                "# refinery:qfwatch-precompact")


def load_config():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("targets"), dict):
        raise ValueError(f"{CONFIG_PATH}: no targets")
    return config


def target_of(config, name):
    if name not in config["targets"]:
        raise SystemExit(f"qfwatch: no target named {name!r} in {CONFIG_PATH}")
    return config["targets"][name]


def number(config, key):
    value = config[key]
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{key}: expected a nonnegative number")
    return float(value)


def say(message):
    print(f"{time.strftime('%F %T')} {message}", flush=True)


def write_file(path, text, mode=0o644):
    """Write a whole file or none of it: a half-written handoff still reads as fresh."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def read_number(path):
    try:
        return float(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError, TypeError):
        return 0.0


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except (OSError, TypeError):
        return ""


def log(target, message):
    path = target.get("log_file")
    if not path:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"=== QFWATCH {time.strftime('%F %T')} {message}\n")
    except OSError as exc:
        say(f"could not write the log: {exc}")


def notify(target, subject, body, once_as=None):
    """Report a fault. With once_as, only the first of a run of the same fault is sent."""
    fault_file = target.get("fault_file")
    if once_as and fault_file:
        if read_text(fault_file).splitlines()[:1] == [once_as]:
            say(f"the same fault continues ({once_as}): already reported")
            return
        write_file(fault_file, f"{once_as}\n{int(time.time())}\n")
    say(f"fault: {subject}")
    log(target, f"fault: {subject}")
    argv = list(target.get("notify_argv") or [])
    if not argv:
        return
    try:
        path = write_file(Path(target["state_file"]).parent / "qfwatch-fault.md",
                          f"{subject}\n\n{body}\n")
        subprocess.run(argv + [str(path)], timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        say(f"could not send the fault message: {exc}")


def clear_fault(target):
    fault_file = target.get("fault_file")
    if fault_file:
        Path(fault_file).unlink(missing_ok=True)


# --- tmux ----------------------------------------------------------------------

def tmux(target, *args):
    argv = ["tmux"]
    socket = target.get("tmux_socket")
    if socket:
        argv += ["-S", socket]
    # tmux gives a new window the PATH of the client that opens it and ignores `-e PATH=`
    # (3.5a), so the client itself has to run with the target's PATH.
    path = (target.get("window_env") or {}).get("PATH")
    env = {**os.environ, "PATH": path} if path else None
    return subprocess.run(argv + list(args), capture_output=True, text=True, check=False, env=env)


def exact(target):
    """The session by its exact name; a bare `-t qf` also matches a session called qf-other."""
    return f"={target['tmux_session']}"


def windows(target):
    """Window ids of the target's OWN windows, oldest first. Nothing else is listed."""
    result = tmux(target, "list-windows", "-t", f"{exact(target)}:",
                  "-F", "#{window_id} #{window_name}")
    if result.returncode != 0:
        return []
    found = [line.split(" ", 1) for line in result.stdout.splitlines() if " " in line]
    return sorted((window for window, name in found
                   if name == target["window_name"] and re.fullmatch(r"@\d+", window)),
                  key=lambda window: int(window[1:]))


def pane_pids(target, window_id):
    result = tmux(target, "list-panes", "-t", window_id, "-F", "#{pane_pid}")
    return [line for line in result.stdout.split() if line.isdigit()]


# --- processes --------------------------------------------------------------------

def argv_of(pid):
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [token for token in raw.decode("utf-8", "replace").split("\0") if token]


def process_table():
    """Parent and start time of every process. Command lines are read only where needed."""
    table = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        after = stat.rpartition(")")[2].split()
        if len(after) < 20:
            continue
        table[int(entry.name)] = {"ppid": int(after[1]), "start_ticks": int(after[19])}
    return table


def claude_under(pids, table=None):
    """The claude process nearest to any of these pids, or None when none runs under them."""
    table = process_table() if table is None else table
    children = {}
    for pid, info in table.items():
        children.setdefault(info["ppid"], []).append(pid)
    queue, seen = [int(pid) for pid in pids], set()
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        argv = argv_of(pid) if pid in table else []
        if any(Path(token).name == "claude" for token in argv):
            return {**table[pid], "argv": argv}
        queue += children.get(pid, [])
    return None


def live_claude(target):
    """The claude in the newest of the target's own windows that holds one, or None."""
    table = process_table()
    for window in reversed(windows(target)):
        claude = claude_under(pane_pids(target, window), table)
        if claude:
            return claude
    return None


def started_at(process):
    """When a process started, as a timestamp."""
    uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    return time.time() - uptime + process["start_ticks"] / os.sysconf("SC_CLK_TCK")


def argv_session_id(argv):
    """The id after --session-id. Its command line can't name another session, a file can."""
    for option, value in zip(argv, argv[1:]):
        if option == "--session-id" and SESSION_ID.fullmatch(value):
            return value
    return ""


def armed_watches(pattern):
    """PR watchers the replaced session left running: (script, PR number, head)."""
    found = set()
    for pid in process_table():
        argv = argv_of(pid)
        script = next((token for token in argv if pattern in token and token.endswith(".py")), "")
        if not script:
            continue
        rest = argv[argv.index(script) + 1:]
        if len(rest) == 2 and rest[0].isdigit() and re.fullmatch(r"[0-9a-f]{40}", rest[1]):
            found.add((Path(script).name, rest[0], rest[1]))
    return sorted(found)


# --- context samples ------------------------------------------------------------------

def read_sample(path):
    try:
        sample = json.loads(Path(path).read_text(encoding="utf-8"))
        float(sample["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    sample["path"] = str(path)
    return sample


def newest_sample(target, since):
    """A last resort: the newest sample of ANY session in this directory, written after since."""
    directory = Path(target.get("context_state_dir") or "")
    newest = None
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            sample = read_sample(path)
            if sample and float(sample["ts"]) > since and (
                    newest is None or float(sample["ts"]) > float(newest["ts"])):
                newest = sample
    return newest


def session_sample(target, claude):
    """(session id, sample) of this live claude; never those of a session before it.

    A session started by hand has no id on its command line. A target with sample_fallback
    then uses the newest sample written since that claude started, which is right only where
    one account runs one session. The manager's directory holds every project's sessions, so
    for the manager such a session stays unknown.
    """
    if claude is None:
        return "", None
    session_id = argv_session_id(claude["argv"])
    if session_id:
        return session_id, read_sample(Path(target["context_state_dir"]) / f"{session_id}.json")
    sample = newest_sample(target, started_at(claude)) if target.get("sample_fallback") else None
    return (Path(sample["path"]).stem if sample else ""), sample


def transcript_path(target, session_id):
    directory = target.get("transcript_dir")
    return Path(directory) / f"{session_id}.jsonl" if directory and session_id else None


def transcript_mtime(target, session_id):
    path = transcript_path(target, session_id)
    try:
        return path.stat().st_mtime if path else 0.0
    except OSError:
        return 0.0


def working_since(target, session_id, sample_ts, written, idle_gap):
    """When this session was first seen writing its transcript past this old sample.

    An idle session that wakes writes its transcript before its status line renders, so for a
    moment it looks like one whose status line is broken. Only time tells them apart, and each
    tick is a new process, so the start is kept in a file. It counts for one session and one
    sample, and starts again when the transcript stood still for longer than idle_gap.
    """
    path = Path(f"{target['state_file']}.working")
    since = written
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        if seen["session"] == session_id and seen["sample_ts"] == sample_ts and \
                0 <= written - seen["written"] <= idle_gap:
            since = float(seen["since"])
    except (OSError, ValueError, KeyError, TypeError):
        pass                        # no usable record: the clock starts now
    write_file(path, json.dumps({"session": session_id, "sample_ts": sample_ts,
                                 "since": since, "written": written}) + "\n")
    return since


def check_hook():
    """Which markers of the context hook and the backstop are missing from this account."""
    path = Path(os.environ.get("CLAUDE_HOME") or "~/.claude").expanduser() / "settings.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return [f"no settings file at {path}"]
    return [f"{path}: {marker} is not wired" for marker in HOOK_MARKERS if marker not in raw]


# --- the handoff ----------------------------------------------------------------------

def build_handoff(target, reason, transcript=None):
    """The handoff nobody wrote. Never written over the session's own handoff.

    transcript: the session's transcript when the caller was told it, as the backstop is.
    """
    lines = [f"# Handoff written by qfwatch ({reason})", "",
             f"Written {time.strftime('%F %T')} by the watcher, not by the session.",
             f"It holds only what qfwatch can see from outside. {target['handoff_path']} and",
             "the transcript hold the rest; read whichever is newer than this file.",
             "", "## Re-arm these first"]
    watches = armed_watches(target.get("watch_pattern") or "watch")
    lines += [f"- {script} PR {pr} head {head}" for script, pr, head in watches] \
        or ["- no PR watcher was running."]
    lines += ["- The mailbox Monitor: the standing orders say to arm it before anything else.",
              "", "## Mail not yet answered"]
    mail_dir = Path(target.get("mail_dir") or "")
    mail = sorted(path.name for path in mail_dir.glob("*.json")) if mail_dir.is_dir() else []
    lines += [f"- {name}" for name in mail] or ["- the inbox was empty."]
    lines += ["", "## Where the rest is"]
    path = Path(transcript) if transcript else None
    if path is None:
        session_id, _ = session_sample(target, live_claude(target))
        path = transcript_path(target, session_id)
    if path and path.exists():
        lines.append(f"- Transcript of the session that was replaced: {path}")
    lines += ["- The job in hand, its next step, and anything William said in that session are",
              "  only in that transcript. Read its last messages before you act.", ""]
    return write_file(target["auto_handoff_path"], "\n".join(lines) + "\n")


def file_age(path):
    try:
        return time.time() - Path(path).stat().st_mtime
    except (OSError, TypeError):
        return None


def handoff_age(target):
    """The age of the newest handoff of either kind, or None when there is neither."""
    ages = [age for age in (file_age(target.get("handoff_path")),
                            file_age(target.get("auto_handoff_path"))) if age is not None]
    return min(ages) if ages else None


# --- the prompt --------------------------------------------------------------------------

def section(text, path, start=None, end=None):
    lines = text.splitlines()
    if end is not None:
        for index, line in enumerate(lines):
            if line.strip() == end.strip():
                return "\n".join(lines[:index + 1])
        raise SystemExit(f"qfwatch: {path} has no line {end!r}")
    for index, line in enumerate(lines):
        if line.startswith(start):
            return "\n".join(lines[index:])
    raise SystemExit(f"qfwatch: {path} has no line starting {start!r}")


def write_prompt(target):
    """The new prompt: standing orders, both handoffs, the facts footer. Not the old job."""
    if target.get("prompt_mode") == "fixed":
        return write_file(target["prompt_path"], target["prompt_text"], mode=0o600)
    directory = Path(target["prompt_dir"])
    files = sorted(directory.glob(target.get("prompt_glob") or "prompt-*.txt"))
    if not files:
        raise SystemExit(f"qfwatch: no prompt file in {directory}")
    text = files[-1].read_text(encoding="utf-8")
    orders = section(text, files[-1], end=target["orders_end"])
    facts = section(text, files[-1], start=target["facts_start"])
    resume = target["resume_line"].format(handoff=target["handoff_path"],
                                          auto_handoff=target["auto_handoff_path"])
    return write_file(directory / f"prompt-{time.strftime('%Y%m%dT%H%M%S')}.txt",
                      f"{orders}\n\n{resume}\n\n\n{facts}\n", mode=0o600)


# --- start, close, restart --------------------------------------------------------------

def alive_and_logging(config, target, window_id, session_id):
    """Up means: a claude that settles, writes its own transcript, and is alive after that.

    A claude that exits after three seconds - a bad option, a broken settings file - used to
    count as up, and the old session was closed on the strength of it. The transcript is waited
    for, not looked at once: claude creates it only after its SessionStart hooks have run, 21 to
    26 seconds after the start on dma64 (four starts, 2026-12-28).
    """
    def alive():
        return claude_under(pane_pids(target, window_id)) is not None

    verify = number(config, "start_verify_seconds")
    deadline = time.time() + verify
    while not alive():
        if time.time() >= deadline:
            say(f"no claude started in {window_id} within {verify:g}s")
            return False
        time.sleep(0.2)
    settle, wait = (number(config, key) for key in
                    ("start_settle_seconds", "transcript_wait_seconds"))
    path = transcript_path(target, session_id)
    deadline = time.time() + wait
    time.sleep(settle)
    while True:
        # Look for the file first: a claude that wrote it and then died is not up.
        written = path is None or path.exists()
        if not alive():
            say(f"the claude in {window_id} did not last")
            return False
        if written:
            return True
        if time.time() >= deadline:
            say(f"the new session wrote no transcript at {path} within {wait:g}s")
            return False
        time.sleep(0.2)


def start(config, target):
    """Open a new window. Returns (window_id, session_id), or (None, None)."""
    prompt = write_prompt(target)
    session_id = str(uuid.uuid4())
    argv = list(target["claude_argv"]) + ["--session-id", session_id]
    inner = " ".join(shlex.quote(token) for token in argv)
    command = (f'{inner} "$(cat {shlex.quote(str(prompt))})"; '
               'echo "claude exited rc=$?"; exec bash')
    if target.get("ensure_session") and \
            tmux(target, "has-session", "-t", exact(target)).returncode != 0:
        tmux(target, "new-session", "-d", "-s", target["tmux_session"], "-c", target["cwd"])
        say(f"the tmux session {target['tmux_session']} was gone: started it again")
    new_window = ["new-window", "-P", "-F", "#{window_id}", "-t", f"{exact(target)}:",
                  "-n", target["window_name"], "-c", target["cwd"]]
    for key, value in (target.get("window_env") or {}).items():
        new_window += ["-e", f"{key}={value}"]
    before = set(windows(target))
    shell = list(target.get("shell_argv") or ["bash", "-c"])
    result = tmux(target, *new_window, *shell, command)
    window_id = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"@\d+", window_id):
        say(f"the new window did not open: {result.stderr.strip()}")
        return None, None
    if window_id in before:
        say(f"tmux reused the window id {window_id}: touching nothing")
        return None, None
    tmux(target, "select-window", "-t", window_id)
    if not alive_and_logging(config, target, window_id, session_id):
        say(f"closing {window_id} again; the old session stays as it is")
        tmux(target, "kill-window", "-t", window_id)
        return None, None
    say(f"the new session is up in window {window_id}, id {session_id}, prompt {prompt}")
    return window_id, session_id


def close(target, keep=None, dry_run=False):
    """Close the target's own windows except the newest. No other window is touched."""
    found = windows(target)
    if not found:
        say("this target has no window to close")
        return []
    keep = keep or found[-1]
    closed = []
    for window_id in found:
        if window_id == keep:
            continue
        if dry_run:
            say(f"would close {window_id}")
        elif tmux(target, "kill-window", "-t", window_id).returncode == 0:
            closed.append(window_id)
            say(f"closed {window_id}")
    say(f"kept the newest: {keep}")
    return closed


def restart(config, target, reason):
    """Start the new session and verify it BEFORE closing the old one. Never the reverse."""
    now = time.time()
    attempted = read_number(target["stamp_file"])
    gap = number(config, "min_restart_gap_seconds")
    if now - attempted < gap:
        say(f"a restart was tried {int(now - attempted)}s ago: "
            f"not starting another within {int(gap)}s")
        return 1
    if target.get("requires_handoff"):
        # Refusing here left the restart word standing for good, which also kept tick() from ever
        # reaching the 80% check, and told nobody. A thin handoff beside the old one beats that.
        age = handoff_age(target)
        if age is None or age > number(config, "handoff_max_age_seconds"):
            state = "missing" if age is None else f"{int(age / 60)} minutes old"
            say(f"the newest handoff is {state}: writing the automatic one beside it")
            build_handoff(target, f"{reason}; the session's own handoff was {state}")
    old = windows(target)
    # The attempt stamp paces the retries; the success stamp, written at the end, is what
    # decides whether a restart request is older than the last restart that happened.
    write_file(target["stamp_file"], f"{int(now)}\n")
    say(f"restart asked ({reason}): starting the new session, then closing the old one")
    try:
        window_id, session_id = start(config, target)
    except SystemExit as exc:       # no usable prompt file: report it like any other failed start
        say(str(exc))
        window_id = None
    if window_id is None:
        notify(target, "qfwatch could not start a replacement session",
               f"Target window {target['window_name']}: the new window did not come up, so the "
               f"old session is still running and was not closed. Reason for the restart: "
               f"{reason}. Nothing else was touched.", once_as="start-failed")
        log(target, f"restart failed ({reason}); the old session was kept")
        return 2
    for window in old:
        if window != window_id:
            tmux(target, "kill-window", "-t", window)
            say(f"closed the old window {window}")
    write_file(target["success_file"], f"{int(time.time())}\n")
    clear_fault(target)
    log(target, f"restart done ({reason}) -> {window_id} session {session_id}")
    return 0


# --- the tick ---------------------------------------------------------------------------

def tick(config, target, name):
    state = Path(target["state_file"])
    if read_text(state).splitlines()[:1] == ["restart"]:
        try:
            asked = state.stat().st_mtime
        except OSError:
            asked = time.time()
        if asked <= read_number(target["success_file"]):
            say("an old request, from before the last restart: ignored")
            write_file(state, "watch\n")
            return 0
        code = restart(config, target, "asked by the session")
        if code == 0:
            # Only a restart that happened clears the word; a refusal is retried next tick.
            write_file(state, "watch\n")
        return code

    claude = live_claude(target)
    if claude is None:
        clear_fault(target)
        return 0
    session_id, sample = session_sample(target, claude)
    if sample is None:
        if time.time() - started_at(claude) < number(config, "stale_grace_seconds"):
            return 0        # it has only just started: no status line has been drawn yet
        notify(target, f"qfwatch sees no context sample for the {name}",
               "A claude process is running in that target's window, but there is no sample "
               f"for session {session_id or 'unknown'} in {target.get('context_state_dir')}. "
               "Either the context percentage hook is not wired in that account (run "
               "scripts/context_pct/install_settings.py install), or qfwatch did not start "
               "this session and cannot tell which sample is its own. Until that is fixed it "
               "can act only on the restart word.", once_as="no-sample")
        return 0
    age = time.time() - float(sample["ts"])
    if age > number(config, "sample_max_age_seconds"):
        # An idle session renders no status line, so an old sample is normal. It is a fault
        # only when the session has kept writing its transcript for the grace period since.
        grace = number(config, "stale_grace_seconds")
        sample_ts = float(sample["ts"])
        written = transcript_mtime(target, session_id)
        if written > sample_ts + grace and \
                written - working_since(target, session_id, sample_ts, written, grace) >= grace:
            notify(target, f"qfwatch's context sample for the {name} is stale",
                   f"The newest sample ({sample.get('path')}) is {int(age / 60)} minutes old "
                   "while the session keeps writing its transcript, so it is working and the "
                   "status line is not rendering. qfwatch is blind to the context level until "
                   "that is fixed.", once_as="stale-sample")
        return 0
    try:
        pct = float(sample["pct"])
    except (KeyError, TypeError, ValueError):
        return 0
    if pct >= number(config, "restart_pct"):
        say(f"the context is at {int(pct)}%: writing the automatic handoff, then restarting")
        build_handoff(target, f"the context was at {int(pct)}%")
        return restart(config, target, f"the context was at {int(pct)}%")
    clear_fault(target)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["tick", "check-hook"])
    parser.add_argument("--target", default="manager")
    args = parser.parse_args()
    if args.command == "check-hook":
        problems = check_hook()
        print("\n".join(problems) if problems else "the context hook and the backstop are wired")
        return 1 if problems else 0
    config = load_config()
    return tick(config, target_of(config, args.target), args.target)


if __name__ == "__main__":
    sys.exit(main())
