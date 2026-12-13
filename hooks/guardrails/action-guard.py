#!/usr/bin/env python3
"""Claude Code PreToolUse guard for lab actions and approved sheets."""

import fnmatch
import functools
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from urllib.parse import urlsplit

ROOTS_FILE = Path(__file__).resolve().parents[2] / "config/action-guard-roots.txt"
PUSH_HOSTS = Path.home() / ".config/uj-guards/action-guard-push-hosts"
TOOL_PREFIXES = ("mcp__claude-artifacts__", "mcp__claude_ai_")
BLOCKED_TOOLS = {
    "Artifact", "WebFetch", "WebSearch", "RemoteTrigger",
    "mcp__delegate__ask_agy", "mcp__delegate__ask_agy_packet",
    "mcp__delegate__ask_codex", "mcp__delegate__ask_openai",
}
BLOCKED_COMMANDS = set("""
    gh rclone ssh scp sftp ftp nc ncat socat lp lpr prusa-slicer orca-slicer
    bambu-studio mail sendmail mutt
""".split())
READ_ONLY = set("cat ls stat sha256sum sha1sum md5sum head tail diff cmp file wc less grep".split())
WRAPPER_OPTIONS = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "sudo": {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
             "-C", "--close-from", "-D", "--chdir", "-R", "--chroot", "-T", "--command-timeout"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "nohup": set(), "command": set(), "exec": {"-a"},
}
ASSIGNMENT = re.compile(r"[a-zA-Z_]\w*=")
# Git config keys that change where git sends data or which program carries it.
REDIRECT_KEY = re.compile(r"(remote\.|url\.|include\.|includeif\.|core\.sshcommand$|.*insteadof$)")
READ_CONFIG = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list"}
WRITE_CONFIG = {"--add", "--replace-all", "--unset", "--unset-all", "--rename-section", "--remove-section",
                "--edit", "-e"}
WRITE_SUBCOMMANDS = {"set", "unset", "rename-section", "remove-section", "edit"}
# Environment that does the same for one call: GIT_CONFIG_PARAMETERS/COUNT/KEY_n, GIT_SSH(_COMMAND).
GIT_ENV = re.compile(r"GIT_(CONFIG|SSH)\w*=")
PUNCTUATION = ";|&()<>\n"
CURL_UPLOAD = {"--upload-file", "--data", "--data-binary", "--data-raw",
               "--data-urlencode", "--form", "--form-string", "--json"}
WGET_UPLOAD = {"--post-data", "--post-file", "--body-data", "--body-file"}


def parts(path):
    return tuple(part for part in path.split(os.sep) if part)


def load_roots(path):
    with open(path, encoding="utf-8") as file:
        return tuple(parts(os.path.normpath(line)) for raw in file
                     if os.path.isabs(line := raw.strip()))


def resolve(cwd, value):
    joined = os.path.join(cwd, os.path.expanduser(value))
    lexical = parts(os.path.abspath(joined))
    try:
        return lexical, parts(os.path.realpath(joined))
    except (ValueError, UnicodeError):
        # Malformed filesystem paths still receive lexical and string checks.
        return (lexical,)


def matches(path, pattern):
    return all(fnmatch.fnmatchcase(part, segment) for part, segment in zip(path, pattern))


def inside(paths, roots):
    return any(len(path) >= len(root) and matches(path, root)
               for path in paths for root in roots)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            yield from strings(item)


def pieces(word):
    yield word
    if "=" in word:
        yield from word.split("=")


def unwrap(words):
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if ASSIGNMENT.match(word):
            continue
        name = os.path.basename(word)
        if name not in WRAPPER_OPTIONS:
            return name, words[i:]
        while i < len(words) and words[i].startswith("-"):
            option = words[i]
            i += 1
            if option == "--":
                break
            if option in WRAPPER_OPTIONS[name]:
                i += 1
        if name == "timeout":
            i += 1
    return "", []


def commands(command):
    """Keep redirection targets for path checks but out of command arguments."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    words, argv, outputs = [], [], []
    redirect = None
    for token in lexer:
        if token and all(c in PUNCTUATION for c in token):
            for op in re.findall(r"&>>?|>\||>&|>>?|<&|<+|[;|&()\n]", token):
                if ">" in op or "<" in op:
                    redirect = op
                    if len(argv) == 1 and argv[0].isdigit():
                        argv.pop()
                elif op == "\n" and redirect:
                    continue
                else:
                    if words:
                        yield words, outputs, *unwrap(argv)
                    words, argv, outputs = [], [], []
                    redirect = None
            continue
        words.append(token)
        if redirect:
            if ">" in redirect:
                outputs.append(token)
            redirect = None
        else:
            argv.append(token)
    if words:
        yield words, outputs, *unwrap(argv)


def rough_commands(command):
    """Keep checking commands when shlex cannot balance shell quotes."""
    for segment in re.split(r"[;|&()\n]+", command):
        words = [word.strip("'\"") for word in segment.split()]
        if not words:
            continue
        name, args = unwrap(words)
        # A4 checks words first, so expose attached redirect targets there too.
        if ">" in segment:
            targets = [part.strip("'\"") for word in words
                       for part in word.split(">")[1:] if part]
            words.extend(targets)
            yield words, words, name, args
        else:
            yield words, [], name, args


SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "mksh", "busybox"}
MAX_NESTING = 4
XARGS_VALUE_OPTIONS = set("-a -d -E -e -I -i -L -l -n -P -s".split()) | {
    "--arg-file", "--delimiter", "--eof", "--replace", "--max-lines", "--max-args",
    "--max-procs", "--max-chars", "--process-slot-var"}


class NestingError(Exception):
    """A command hides commands deeper than MAX_NESTING levels; the hook denies it."""


def parse(command):
    try:
        return list(commands(command))
    except ValueError:
        return list(rough_commands(command))


def inner_commands(name, args):
    """Command strings or argv lists that a wrapper command runs: sh -c, eval, xargs, find -exec."""
    if name in SHELLS:
        if name == "busybox" and args and os.path.basename(args[0]) in SHELLS:
            args = args[1:]
        for i, arg in enumerate(args):
            if arg == "--":
                break
            # -c, or combined short flags such as -lc / -ec; the command string is the next operand.
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg):
                operands = [a for a in args[i + 1:] if not a.startswith("-")]
                if operands:
                    yield operands[0]
                return
    elif name == "eval" and args:
        yield " ".join(args)
    elif name == "xargs":
        rest = iter(args)
        for arg in rest:
            if arg == "--":
                yield list(rest)
                return
            if not arg.startswith("-"):
                yield [arg, *rest]
                return
            if arg in XARGS_VALUE_OPTIONS:
                next(rest, None)
    elif name == "find":
        argv = None
        for arg in args:
            if arg in {"-exec", "-execdir", "-ok", "-okdir"}:
                argv = []
            elif argv is not None and arg in {";", "+", "\\;"}:
                yield argv
                argv = None
            elif argv is not None:
                argv.append(arg)
        if argv:
            yield argv


def expand(calls, depth=0):
    """Yield each call, then the calls hidden inside it (sh -c, eval, xargs, find -exec)."""
    for words, outputs, name, args in calls:
        yield words, outputs, name, args
        for inner in inner_commands(name, args):
            if depth >= MAX_NESTING:
                raise NestingError
            if isinstance(inner, str):
                yield from expand(parse(inner), depth + 1)
            elif inner:
                yield from expand([(inner, [], *unwrap(inner))], depth + 1)


def uploads(name, args):
    curl = name == "curl"
    options = iter(args)
    for arg in options:
        if arg == "--":
            break
        flag, equals, value = arg.partition("=")
        if flag in (CURL_UPLOAD if curl else WGET_UPLOAD):
            return True
        if flag == ("--request" if curl else "--method"):
            method = value if equals else next(options, "")
            if method.upper() not in {"GET", "HEAD"}:
                return True
        elif curl and not equals and flag in {"--header", "--output", "--user", "--url"}:
            next(options, None)
        elif curl and arg.startswith("-") and not arg.startswith("--"):
            for i, char in enumerate(arg[1:], 2):
                if char in "TdF":
                    return True
                if char == "X":
                    method = arg[i:] or next(options, "")
                    if method.upper() not in {"GET", "HEAD"}:
                        return True
                    break
                if char in "AbcCeEHmouUwxyYzKQrDtP":
                    # Remaining characters belong to the option's value.
                    if not arg[i:]:
                        next(options, None)
                    break
    return False


def url_host(url):
    """Accept URL and Git's scp-like syntax, excluding local paths."""
    if "://" in url:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.scheme == "file":
            return None
        if ":" in host:
            host = f"[{host}]"
        return host if parsed.port is None else f"{host}:{parsed.port}"
    match = re.fullmatch(r"(?:[^/@:]+@)?(\[[^]]+\]|[^/:@\s]+):(?!:).+", url)
    return match[1].lower() if match else None


def push_hosts_file():
    return Path(os.environ.get("ACTION_GUARD_PUSH_HOSTS_FILE", PUSH_HOSTS))


def allowed_hosts(hosts):
    return {line.strip().lower() for line in hosts.read_text(encoding="utf-8").splitlines()}


VALUE_OPTIONS = {
    "--data", "--data-binary", "--data-raw", "--data-urlencode", "--json", "--form",
    "--form-string", "--upload-file", "--header", "--request", "--output", "--user",
    "--user-agent", "--referer", "--cookie", "--cookie-jar", "--proxy", "--config",
    "--post-data", "--post-file", "--body-data", "--body-file", "--method",
    "--output-document", "--output-file", "--append-output",
}
SHORT_VALUE = set("dFTHXouAebcxKOaP")


def upload_allowed(args):
    """True when the request has URL operands and every one is an allowed host.

    Option values (a -d body, a header) are skipped: they travel to the URL's
    host, so a link inside a PR body is not a second destination.
    """
    urls = []
    operands = iter(args)
    for arg in operands:
        if arg == "--url":
            urls.append(next(operands, ""))
        elif arg.startswith("--url="):
            urls.append(arg.partition("=")[2])
        elif arg.startswith("--"):
            if arg in VALUE_OPTIONS:
                next(operands, None)
        elif arg.startswith("-") and len(arg) > 1:
            if arg[-1] in SHORT_VALUE and not any(c in SHORT_VALUE for c in arg[1:-1]):
                next(operands, None)
        elif "://" in arg:
            urls.append(arg)
    if not urls:
        return False
    try:
        allowed = allowed_hosts(push_hosts_file())
        return all(url_host(url) in allowed for url in urls)
    except (OSError, ValueError):
        return False


def push_allowed(cwd, remote, hosts, configs=()):
    try:
        allowed = allowed_hosts(hosts)
        overrides = [part for config in configs for part in ("-c", config)]
        url = subprocess.check_output(
            ["git", "-C", cwd, *overrides, "remote", "get-url", "--push", remote],
            stderr=subprocess.DEVNULL, text=True, timeout=2,
        )
        return url_host(url.strip()) in allowed
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def git_dir(cwd, args):
    """Directory git runs in: cwd, moved by each -C option."""
    args = iter(args)
    for arg in args:
        if not arg.startswith("-"):
            break
        if arg == "-C":
            cwd = os.path.join(cwd, os.path.expanduser(next(args, "")))
        elif arg in {"-c", "--git-dir", "--work-tree", "--namespace"}:
            next(args, None)
    return cwd


def config_key(setting):
    """`key=value` (from -c) or `key=ENVVAR` (from --config-env) -> lower-case key."""
    return setting.partition("=")[0].lower()


def config_write(args):
    """True when `git config <args>` may change a key that redirects where git sends data."""
    operands = [arg for arg in args if not arg.startswith("-")]
    if READ_CONFIG & set(args) or (operands and operands[0] in {"get", "list"}):
        return False
    if not any(REDIRECT_KEY.match(operand.lower()) for operand in operands):
        return False
    # `git config <key>` with no value only reads it. A value, a write option or a write subcommand changes it.
    # An option that takes a value (--file x) adds an operand, so it errs towards "write".
    return bool(WRITE_CONFIG & set(args)) or operands[0] in WRITE_SUBCOMMANDS or len(operands) >= 2


def git_denial(cwd, args):
    cwd = git_dir(cwd, args)
    args = iter(args)
    configs = []
    for subcommand in args:
        if not subcommand.startswith("-"):
            break
        if subcommand == "-c":
            configs.append(next(args, ""))
        elif subcommand == "--config-env":
            configs.append(next(args, ""))
        elif subcommand.startswith("--config-env="):
            configs.append(subcommand.partition("=")[2])
        elif subcommand in {"-C", "--git-dir", "--work-tree", "--namespace"}:
            next(args, None)
    else:
        subcommand = None
    # A -c override can point origin, or the Gitea URL itself, somewhere else for this one call.
    if any(REDIRECT_KEY.match(config_key(config)) for config in configs):
        return "git -c"
    if subcommand is None:
        return None
    if subcommand == "config":
        args = list(args)
        return "git config" if config_write(args) else None
    if subcommand == "remote":
        if next((arg for arg in args if not arg.startswith("-")), None) in {"add", "set-url"}:
            return "git remote"
    if subcommand != "push":
        return None

    remote = None
    options = True
    for arg in args:
        if options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            if (arg in {"--repo", "--mirror", "--receive-pack", "--exec"}
                    or arg.startswith(("--repo=", "--receive-pack=", "--exec="))):
                return "git push"
            if arg in {"-o", "--push-option"}:
                next(args, None)
        elif remote is None:
            remote = arg
    if remote is not None and (not remote or any(c in remote for c in "/:@")):
        return "git push"
    hosts = push_hosts_file()
    if not push_allowed(cwd, remote or "origin", hosts, configs):
        return f"git push ({hosts})"
    return None


def outbound(cwd, name, args):
    if name in BLOCKED_COMMANDS:
        return name
    # A shell with neither -c nor a script file reads its commands from stdin, where the hook can't see them.
    if name in SHELLS and name != "busybox" and not any(not arg.startswith("-") for arg in args) \
            and not any(re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg) for arg in args):
        return f"{name} reading stdin"
    if name in {"curl", "wget"} and uploads(name, args) and not upload_allowed(args):
        return name
    if name == "rsync" and any(re.match(r"^(?:\[[^]]+\]|[^/:]+):", arg)
                               for arg in args if not arg.startswith("-")):
        return name
    if name == "git":
        return git_denial(cwd, args)
    return None


def moves(cwd, calls):
    """Directories a Bash command works in besides cwd: cd/pushd targets and git -C."""
    for _, _, name, args in calls:
        operands = [arg for arg in args if not arg.startswith("-")]
        if name in {"cd", "pushd"} and operands:
            yield operands[0]
        elif name == "git":
            yield git_dir(cwd, args)


def blocked(rule, matched):
    return True, rule, f"action-guard {rule} matched: {matched}"


def decide(payload, roots):
    malformed = blocked("parse", "malformed tool call")
    if not isinstance(payload, dict):
        return malformed
    tool, inputs, cwd = (payload.get(key) for key in ("tool_name", "tool_input", "cwd"))
    if not (isinstance(tool, str) and tool.strip() and isinstance(inputs, dict)
            and isinstance(cwd, str) and os.path.isabs(cwd) and "\0" not in cwd):
        return malformed

    calls = []
    paths = []
    if tool == "Bash":
        command = inputs.get("command")
        if not isinstance(command, str) or not command.strip():
            return malformed
        try:
            calls = list(expand(parse(command)))
        except NestingError:
            return blocked("A3", "shell nesting too deep")
        values =(part for words, *_ in calls for word in words for part in pieces(word))
    else:
        if tool in {"Write", "Edit", "MultiEdit", "NotebookEdit"}:
            paths = [inputs[key] for key in ("file_path", "notebook_path") if key in inputs]
            if not paths or not all(isinstance(p, str) and p for p in paths):
                return malformed
        values = strings(inputs)
    if any(os.path.basename(value) == "publish.mjs" for value in values):
        return blocked("A1", "publish.mjs")

    approved_roots = tuple(root + ("approved",) for root in roots or ())

    @functools.cache
    def approved(value):
        return bool(value and approved_roots and inside(resolve(cwd, value), approved_roots))

    if any(map(approved, paths)):
        return blocked("A4", tool)
    for words, outputs, name, args in calls:
        if any(approved(part) for word in words for part in pieces(word)):
            if (name not in READ_ONLY or "-i" in args or "--in-place" in args
                    or any(a.startswith("--in-place=") for a in args)
                    or any(approved(part) for word in outputs for part in pieces(word))):
                return blocked("A4", tool)

    if roots is None or inside(resolve(os.getcwd(), cwd), roots) or any(
            inside(resolve(cwd, target), roots) for target in moves(cwd, calls)):
        if tool.startswith(TOOL_PREFIXES) or tool in BLOCKED_TOOLS:
            return blocked("A2", tool)
        for words, _, name, args in calls:
            if any(GIT_ENV.match(piece) for word in words for piece in (word, word.lstrip("-"))):
                return blocked("A3", "git environment")
            if match := outbound(cwd, name, args):
                return blocked("A3", match)
    return False, None, ""


def main():
    try:
        try:
            roots = load_roots(os.environ.get("ACTION_GUARD_ROOTS_FILE", ROOTS_FILE))
        except (OSError, UnicodeError):
            roots = None
        try:
            payload = json.load(sys.stdin)
        except (ValueError, RecursionError):
            payload = None
        deny, _, reason = decide(payload, roots)
    except Exception as exc:  # A crashing hook would allow the call.
        deny, reason = True, f"action-guard internal error ({type(exc).__name__})"
    if deny:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
