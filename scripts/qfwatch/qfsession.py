"""Start, close and restart a watched Claude session, by target name.

Every fact about a target lives in config/qfwatch.json; this file holds no
session-specific path. Subcommands:

  tick         decide what the watcher should do right now, and do it
  start        start a new window for the target, and verify a claude runs in it
  close        close the target's older windows, keep the newest
  restart      start, verify, then close the old one
  handoff      write the minimum handoff, for when the session wrote none
  sample       print the newest context sample for the target
  check-hook   is the context percentage hook wired in this account?

Only windows whose name matches the target's own window_name are ever listed,
selected or killed. Every other window in the session is invisible to this file.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(os.environ.get("QFWATCH_CONFIG") or ROOT / "config/qfwatch.json")
HOOK_MARKERS = ("# refinery:context-pct-statusline", "# refinery:context-pct-prompt")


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
    """Write a whole file or none of it: a half-written handoff reads as fresh."""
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


def notify(target, subject, body):
    """Tell the other side something is wrong. Never raises, always logs."""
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


# --- tmux -------------------------------------------------------------------

def tmux(target, *args, check=False):
    argv = ["tmux"]
    socket = target.get("tmux_socket")
    if socket:
        argv += ["-S", socket]
    result = subprocess.run(argv + list(args), capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise SystemExit(f"tmux {' '.join(args)}: {result.stderr.strip()}")
    return result


def windows(target):
    """Window ids of the target's OWN windows, oldest first. Nothing else is listed."""
    result = tmux(target, "list-windows", "-t", target["tmux_session"],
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


# --- processes ----------------------------------------------------------------

def process_table():
    table = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            argv = (entry / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        after = stat.rpartition(")")[2].split()
        if len(after) < 2:
            continue
        table[int(entry.name)] = {"ppid": int(after[1]), "argv": [token for token in argv if token]}
    return table


def claude_under(pids, table=None):
    """True when a claude process runs under any of these pids."""
    table = process_table() if table is None else table
    children = {}
    for pid, info in table.items():
        children.setdefault(info["ppid"], []).append(pid)
    stack, seen = [int(pid) for pid in pids], set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        info = table.get(pid)
        if info and any(Path(token).name == "claude" for token in info["argv"]):
            return True
        stack += children.get(pid, [])
    return False


def session_alive(target):
    """True when one of the target's own windows holds a live claude."""
    table = process_table()
    return any(claude_under(pane_pids(target, window), table) for window in windows(target))


def armed_watches(pattern):
    """PR watchers the replaced session left running: (script, PR number, head)."""
    found = set()
    for info in process_table().values():
        argv = info["argv"]
        script = next((token for token in argv if pattern in token and token.endswith(".py")), "")
        if not script:
            continue
        rest = argv[argv.index(script) + 1:]
        if len(rest) == 2 and rest[0].isdigit() and re.fullmatch(r"[0-9a-f]{40}", rest[1]):
            found.add((Path(script).name, rest[0], rest[1]))
    return sorted(found)


# --- context samples ------------------------------------------------------------

def newest_sample(target):
    directory = Path(target.get("context_state_dir") or "")
    newest = None
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            try:
                sample = json.loads(path.read_text(encoding="utf-8"))
                stamp = float(sample["ts"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if newest is None or stamp > float(newest["ts"]):
                sample["path"] = str(path)
                newest = sample
    return newest


def check_hook():
    """Which markers of the context percentage hook are missing from this account."""
    path = Path(os.environ.get("CLAUDE_HOME") or "~/.claude").expanduser() / "settings.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return [f"no settings file at {path}"]
    return [f"{path}: {marker} is not wired" for marker in HOOK_MARKERS if marker not in raw]


# --- the handoff ------------------------------------------------------------------

def newest_transcript(target):
    directory = Path(target.get("transcript_dir") or "")
    files = sorted(directory.glob("*.jsonl"), key=lambda path: path.stat().st_mtime) \
        if directory.is_dir() else []
    return str(files[-1]) if files else ""


def build_handoff(target, reason):
    """The handoff nobody wrote: what the next session cannot work out by itself."""
    lines = [f"# Handoff written by qfwatch ({reason})", "",
             f"Written {time.strftime('%F %T')}, because the session wrote none itself.",
             "It holds only what qfwatch can see from outside. The transcript holds the rest.",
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
    transcript = newest_transcript(target)
    if transcript:
        lines.append(f"- Transcript of the session that was replaced: {transcript}")
    lines += ["- The job in hand, its next step, and anything William said in that session are",
              "  only in that transcript. Read its last messages before you act.", ""]
    return write_file(target["handoff_path"], "\n".join(lines) + "\n")


def handoff_age(target):
    try:
        return time.time() - Path(target["handoff_path"]).stat().st_mtime
    except OSError:
        return None


# --- the prompt --------------------------------------------------------------------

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
    """The new session's prompt: standing orders, the handoff, the facts footer. No old job."""
    if target.get("prompt_mode") == "fixed":
        return write_file(target["prompt_path"], target["prompt_text"], mode=0o600)
    directory = Path(target["prompt_dir"])
    files = sorted(directory.glob(target.get("prompt_glob") or "prompt-*.txt"))
    if not files:
        raise SystemExit(f"qfwatch: no prompt file in {directory}")
    text = files[-1].read_text(encoding="utf-8")
    orders = section(text, files[-1], end=target["orders_end"])
    facts = section(text, files[-1], start=target["facts_start"])
    resume = target["resume_line"].format(handoff=target["handoff_path"])
    return write_file(directory / f"prompt-{time.strftime('%Y%m%dT%H%M%S')}.txt",
                      f"{orders}\n\n{resume}\n\n\n{facts}\n", mode=0o600)


# --- start, close, restart -------------------------------------------------------

def start(config, target):
    """Open a new window; return its id only once a claude is alive inside it."""
    prompt = write_prompt(target)
    inner = " ".join(shlex.quote(token) for token in target["claude_argv"])
    command = (f'{inner} "$(cat {shlex.quote(str(prompt))})"; '
               'echo "claude exited rc=$?"; exec bash')
    argv = ["new-window", "-P", "-F", "#{window_id}", "-t", target["tmux_session"],
            "-n", target["window_name"], "-c", target["cwd"]]
    for key, value in (target.get("window_env") or {}).items():
        argv += ["-e", f"{key}={value}"]
    before = set(windows(target))
    result = tmux(target, *argv, "bash", "-c", command)
    window_id = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"@\d+", window_id):
        say(f"the new window did not open: {result.stderr.strip()}")
        return None
    if window_id in before:
        say(f"tmux reused the window id {window_id}: touching nothing")
        return None
    tmux(target, "select-window", "-t", window_id)
    deadline = time.time() + number(config, "start_verify_seconds")
    while time.time() < deadline:
        if claude_under(pane_pids(target, window_id)):
            say(f"the new session is up in window {window_id}, prompt {prompt}")
            return window_id
        time.sleep(1)
    say(f"no claude started in {window_id} within "
        f"{int(number(config, 'start_verify_seconds'))}s: closing that window again")
    tmux(target, "kill-window", "-t", window_id)
    return None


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


def restart(config, target, reason, handoff_ready=False):
    """Start the new session and verify it BEFORE closing the old one. Never the reverse."""
    stamp, now = Path(target["stamp_file"]), time.time()
    try:
        last = float(stamp.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last = 0.0
    gap = number(config, "min_restart_gap_seconds")
    if now - last < gap:
        say(f"a restart ran {int(now - last)}s ago: not starting another within {int(gap)}s")
        return 1
    if target.get("requires_handoff") and not handoff_ready:
        age, limit = handoff_age(target), number(config, "handoff_max_age_seconds")
        if age is None:
            say(f"no handoff at {target['handoff_path']}: refusing to restart")
            return 1
        if age > limit:
            say(f"the handoff is {int(age / 60)} minutes old, older than "
                f"{int(limit / 60)}: refusing to restart")
            return 1
    old = windows(target)
    write_file(stamp, f"{int(now)}\n")
    say(f"restart asked ({reason}): starting the new session, then closing the old one")
    window_id = start(config, target)
    if window_id is None:
        notify(target, "qfwatch could not start a replacement session",
               f"Target window {target['window_name']}: the new window did not come up, so the "
               f"old session is still running and was not closed. Reason for the restart: "
               f"{reason}. Nothing else was touched.")
        log(target, f"restart failed ({reason}); the old session was kept")
        return 2
    for window in old:
        if window != window_id:
            tmux(target, "kill-window", "-t", window)
            say(f"closed the old window {window}")
    log(target, f"restart done ({reason}) -> {window_id}")
    return 0


# --- the tick ---------------------------------------------------------------------

def tick(config, target, name):
    state = Path(target["state_file"])
    try:
        word = state.read_text(encoding="utf-8").splitlines()[0].strip()
    except (OSError, IndexError):
        word = ""
    if word == "restart":
        try:
            asked = state.stat().st_mtime
        except OSError:
            asked = time.time()
        try:
            last = float(Path(target["stamp_file"]).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            last = 0.0
        if asked <= last:
            say("an old request, from before the last restart: ignored")
            write_file(state, "watch\n")
            return 0
        code = restart(config, target, "asked by the session")
        if code == 0:
            # Only a restart that happened clears the word; a refusal is retried next tick.
            write_file(state, "watch\n")
        return code

    if not session_alive(target):
        return 0
    sample = newest_sample(target)
    if sample is None:
        notify(target, f"qfwatch sees no context sample for the {name}",
               "A claude process is running in that target's window, but there is no sample in "
               f"{target.get('context_state_dir')}. The context percentage hook is probably not "
               "wired in that account: run scripts/context_pct/install_settings.py install. "
               "Until it is, qfwatch cannot see the context filling up.")
        return 0
    age = time.time() - float(sample["ts"])
    if age > number(config, "sample_max_age_seconds"):
        notify(target, f"qfwatch's context sample for the {name} is stale",
               f"The newest sample ({sample.get('path')}) is {int(age / 60)} minutes old while a "
               "claude process runs. Either the status line stopped rendering or the hook was "
               "removed. qfwatch is blind to the context level until that is fixed.")
        return 0
    try:
        pct = float(sample["pct"])
    except (KeyError, TypeError, ValueError):
        return 0
    if pct >= number(config, "restart_pct"):
        say(f"the context is at {int(pct)}%: writing the handoff myself, then restarting")
        build_handoff(target, f"the context was at {int(pct)}%")
        return restart(config, target, f"the context was at {int(pct)}%", handoff_ready=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["tick", "start", "close", "restart", "handoff",
                                            "sample", "check-hook"])
    parser.add_argument("--target", default="manager")
    parser.add_argument("--reason", default="asked by hand")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "check-hook":
        problems = check_hook()
        print("\n".join(problems) if problems else "the context percentage hook is wired")
        return 1 if problems else 0
    config = load_config()
    target = target_of(config, args.target)
    if args.command == "tick":
        return tick(config, target, args.target)
    if args.command == "start":
        return 0 if start(config, target) else 2
    if args.command == "close":
        close(target, dry_run=args.dry_run)
        return 0
    if args.command == "restart":
        return restart(config, target, args.reason)
    if args.command == "handoff":
        print(build_handoff(target, args.reason))
        return 0
    sample = newest_sample(target)
    if sample is None:
        print("no sample")
        return 1
    sample["age_seconds"] = int(time.time() - float(sample["ts"]))
    print(json.dumps(sample, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
