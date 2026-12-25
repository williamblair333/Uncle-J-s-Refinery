#!/usr/bin/env python3
"""Claude Code PreToolUse guard for configured invention folders.

A Bash line is checked command by command, following `cd`, so a search after `&&`
or inside `$(...)` counts like one on its own. Not followed: a `cd` into a shell
variable, scripts, and commands sent to another host.
"""

import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import sys

ROOTS_FILE = Path(__file__).resolve().parents[2] / "config/invention-roots.txt"
PARSE_REASON = (
    "invention-guard could not parse the tool call; to bypass deliberately: "
    "touch ~/.config/uj-guards/disabled/invention-guard"
)
FIELDS = {
    **dict.fromkeys(("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"),
                    ("file_path", "notebook_path")),
    "Grep": ("path", "glob"),
    "Glob": ("path", "pattern"),
}
FREE_TEXT = frozenset("""
    message prompt content new_string old_string query task body description
    question text summary note title
""".split())
RECURSIVE_MCP = (
    "index_folder", "index_repo", "index_local", "get_file_tree",
    "get_repo_outline", "search_text", "search_symbols",
)
MCP_PATH_KEYS = {"path", "paths", "repo", "folder", "directory", "root"}
# These read stdin, not the current folder, when they are fed by a pipe and name no path.
STDIN_SEARCH = {"rg", "ag"}
SHELLS = {"bash", "sh", "zsh", "dash"}
RECURSIVE_COMMANDS = {"rg", "ag", "find", "fd", "tree", "du", "tar", "zip", "rsync"}
RECURSIVE_FLAGS = {"grep": "rR", "ls": "R", "cp": "rRa", "scp": "r"}
LONG_RECURSIVE_FLAGS = {
    "grep": {"--recursive", "--dereference-recursive"},
    "ls": {"--recursive"},
    "cp": {"--recursive", "--archive"},
}
WRAPPER_VALUE_OPTIONS = {
    "env": {"-u", "--unset"},
    "sudo": {"-u", "--user", "-g", "--group"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "ionice": {"-c", "-n"},
    "stdbuf": set(),
    "command": set(),
    "exec": set(),
    "nohup": set(),
    "time": set(),
}
SHELL_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{"}
DURATION = re.compile(r"[0-9.]+[smhd]?")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1")
SHELL_READS_HEREDOC = re.compile(r"(?:^|[\s;|&(/])(?:bash|sh|zsh|dash)\s[^;|&>\n]*<<")
LONGEST_FOLDER = 4096
SEARCH_VALUE_OPTIONS = {
    "grep": {"--include", "--exclude", "--exclude-dir", "--exclude-from",
             "-A", "-B", "-C", "-m", "--max-count"},
    "rg": {"-g", "--glob", "--iglob", "-t", "-T", "--type", "--type-not",
           "-A", "-B", "-C", "-m", "--max-count", "--ignore-file"},
    "ag": {"-G", "--file-search-regex", "--ignore", "--ignore-dir", "-A", "-B", "-C"},
    "fd": {"-e", "--extension", "-t", "--type", "-E", "--exclude",
           "-d", "--max-depth", "--min-depth", "--exact-depth"},
}
SHELL_SEPARATORS = ";|&()<>\n"
ASSIGNMENT = re.compile(r"[a-zA-Z_]\w*=")
ANATOMY_PATH = re.compile(r"""anatomy-lab[^\s'"]*/inventions(/|$|[^\w-])""")
INVENTIONS_PART = re.compile(r"(^|/)inventions(/|$)")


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


def ancestor_root(paths, roots):
    return next((root for root in roots for path in paths
                 if len(path) < len(root) and matches(path, root[:-1])), None)


def mcp_strings(value, path_field=False):
    if isinstance(value, str):
        yield value, path_field
    elif isinstance(value, dict):
        for key, child in value.items():
            if key == "repo" and not (
                isinstance(child, str) and child.startswith(("/", "~", "./"))
            ):
                continue
            if key not in FREE_TEXT:
                is_path_key = key in MCP_PATH_KEYS or key.endswith(("_path", "_paths"))
                yield from mcp_strings(child, path_field or is_path_key)
    elif isinstance(value, list):
        for child in value:
            yield from mcp_strings(child, path_field)


def shell_words(command):
    command = command.replace("\\\n", " ")
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=SHELL_SEPARATORS)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return re.findall(r"[;|&()<>\n]+|[^\s;|&()<>]+", command)


def without_heredocs(command):
    """Drop heredoc bodies: they are data, and prose in them can look like a command.

    Kept: a body that a shell reads, and $(...) in a body whose end word is unquoted.
    A << without its end word on a later line is no heredoc (1<<n, "<<EOF" in quotes).
    """
    lines, kept, index = command.split("\n"), [], 0
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        index += 1
        for match in HEREDOC.finditer(line):
            end = next((i for i in range(index, len(lines)) if lines[i].strip() == match[2]), None)
            if end is None:
                continue
            body = lines[index:end]
            if SHELL_READS_HEREDOC.search(line):
                kept += body
            elif not match[1]:
                kept += [f": $({text})" for text in lift_substitutions("\n".join(body))[1]]
            index = end + 1
    return "\n".join(kept)


def lift_substitutions(command):
    """Swap each outermost $(...) and `...` for a @subN@ mark; return the text and the insides."""
    kept, inner, index = [], [], 0
    while match := re.compile(r"\$\(|`").search(command, index):
        kept.append(command[index:match.start()])
        end = match.end()
        if match[0] == "`":
            close = command.find("`", end)
            close = len(command) if close < 0 else close
        else:
            depth, close = 1, end
            while close < len(command):
                depth += {"(": 1, ")": -1}.get(command[close], 0)
                if not depth:
                    break
                close += 1
        kept.append(f"@sub{len(inner)}@")
        inner.append(command[end:close])
        index = close + 1
    return "".join(kept) + command[index:], inner


def unwrap(words):
    """Drop assignments, shell keywords and wrappers such as sudo from the front."""
    words = list(words)
    while words:
        wrapper = os.path.basename(words[0])
        if ASSIGNMENT.match(words[0]) or words[0] in SHELL_KEYWORDS:
            words = words[1:]
        elif words[0] == "function":
            words = words[2:]
        elif wrapper in WRAPPER_VALUE_OPTIONS:
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2 if words[0] in WRAPPER_VALUE_OPTIONS[wrapper] else 1:]
            if wrapper == "timeout" and words and DURATION.fullmatch(words[0]):
                words = words[1:]
        else:
            break
    return words


def commands(command, base, depth=0):
    """Yield (folder it runs in, words, fed by a pipe) for each command on a shell line."""
    command, inner = lift_substitutions(without_heredocs(command))
    outer, words, piped, redirect = [], [], False, False
    pending = []        # substitutions of the current command, run in its own folder
    for word in [*shell_words(command), ";"]:
        if not word or any(char not in SHELL_SEPARATORS for char in word):
            pending += [int(n) for n in re.findall(r"@sub(\d+)@", word)]
            if not redirect:        # a redirect's file is no operand
                words.append(word)
            redirect = False
            continue
        if set(word) & set("<>") and set(word) <= set("<>&"):
            redirect = True
            if words and words[-1].isdigit():
                words.pop()         # the 2 of 2>file
            continue
        redirect = False
        for number in pending:
            if number < len(inner) and depth < 3:
                yield from commands(inner[number], base, depth + 1)
        pending = []
        words = unwrap(words)
        if words:
            yield base, words, piped
            if words[0] in {"cd", "pushd"}:
                folder = next((arg for arg in words[1:] if not arg.startswith("-")), "")
                if folder and "$" not in folder and "@sub" not in folder:
                    base = os.path.join(base, os.path.expanduser(folder))
                    if len(base) > LONGEST_FOLDER:      # no real folder; checking it gets slow
                        raise ValueError("folder path too long")
            elif words[0] == "eval" and depth < 3:
                yield from commands(" ".join(words[1:]), base, depth + 1)
            elif os.path.basename(words[0]) in SHELLS and depth < 3:
                script = next((arg for flag, arg in zip(words[1:], words[2:])
                               if re.fullmatch(r"-[a-z]*c", flag)), "")
                yield from commands(script, base, depth + 1)
        words = []
        for char in word:
            if char == "(":
                outer.append(base)
            elif char == ")" and outer:
                base = outer.pop()
        piped = word.strip("\n") in {"|", "|&"}


def recursive_targets(words, piped=False):
    """Yield recursive operands when the command has no inventions exclusion."""
    if not words:
        return
    command, args = os.path.basename(words[0]), words[1:]
    if command not in RECURSIVE_COMMANDS and command not in RECURSIVE_FLAGS:
        return

    flags = RECURSIVE_FLAGS.get(command, "")
    option_args = args[:args.index("--")] if "--" in args else args
    if command not in RECURSIVE_COMMANDS and not any(
        arg in LONG_RECURSIVE_FLAGS.get(command, ())
        or (arg.startswith("-") and not arg.startswith("--")
            and any(flag in arg[1:] for flag in flags))
        for arg in option_args
    ):
        return

    operands = []
    option_paths = []
    excludes_inventions = command == "find" and any(
        "inventions" in third and first in {"-not", "!"} and second == "-path"
        or first == "-path" and "inventions" in second and third == "-prune"
        for first, second, third in zip(args, args[1:], args[2:])
    )
    search = command in {"grep", "rg", "ag", "fd"}
    implicit_pattern = search and not (command == "rg" and "--files" in option_args)
    if command == "tar" and args and not args[0].startswith("-"):
        # Traditional tar options can omit the initial dash.
        args[0] = "-" + args[0]
    options = iter(args)
    for arg in options:
        if arg == "--":
            operands.extend(options)
        elif search and arg in {"-e", "--regexp", "-f", "--file"} and command != "fd":
            next(options, None)
            implicit_pattern = False
        elif search and arg.startswith(("--regexp=", "--file=")):
            implicit_pattern = False
        elif command == "grep" and (arg == "--exclude-dir" or arg.startswith("--exclude-dir=")):
            pattern = arg.partition("=")[2] if "=" in arg else next(options, "")
            excludes_inventions |= fnmatch.fnmatchcase("inventions", pattern)
        elif command == "rg" and (arg in {"-g", "--glob"} or arg.startswith("--glob=")):
            pattern = arg.partition("=")[2] if "=" in arg else next(options, "")
            excludes_inventions |= pattern.startswith("!") and "inventions" in pattern
        elif arg in SEARCH_VALUE_OPTIONS.get(command, ()):
            next(options, None)
        elif command == "tar" and arg in {"-C", "--directory"}:
            option_paths.append(next(options, "."))
        elif command == "fd" and arg in {"--base-directory", "--search-path"}:
            option_paths.append(next(options, "."))
        elif (command == "tar" and arg.startswith("--directory=")
              or command == "fd" and arg.startswith(("--base-directory=", "--search-path="))):
            option_paths.append(arg.split("=", 1)[1])
        elif command == "tar" and (arg == "--file" or re.fullmatch(r"-[a-zA-Z]*f", arg)):
            next(options, None)
        elif command == "find" and arg.startswith(("-", "!")):
            break
        elif not arg.startswith("-"):
            operands.append(arg)
    if command == "zip" or implicit_pattern:
        operands = operands[1:]
    found = option_paths + operands
    if excludes_inventions or (not found and piped and command in STDIN_SEARCH):
        return
    yield from found or (".",)


def blocked(rule, matched, detail=""):
    prefix = f"invention-guard {rule}"
    if detail:
        prefix += f" ({detail})"
    return True, rule, f"{prefix} matched: {matched}"


def decide(payload, roots):
    tool = payload.get("tool_name") if isinstance(payload, dict) else None
    if not isinstance(tool, str) or not tool.strip():
        return True, "parse", PARSE_REASON

    inputs = payload.get("tool_input")
    if not isinstance(inputs, dict):
        inputs = {}
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.getcwd()

    command = inputs.get("command") if tool == "Bash" else None
    strings = []
    lines = []
    targets = ()
    if tool in FIELDS:
        strings = [inputs[key] for key in FIELDS[tool] if isinstance(inputs.get(key), str)]
        if tool in {"Grep", "Glob"}:
            path = inputs.get("path")
            targets = ((cwd, path if isinstance(path, str) and path else "."),)
    elif isinstance(command, str):
        words = shell_words(command)
        strings = [piece for word in words for piece in (word, *re.split("[=:]", word))]
        lines = list(commands(command, cwd))
        targets = ((base, value) for base, line, piped in lines
                   for value in recursive_targets(line, piped))
    elif tool.startswith("mcp__"):
        values = list(mcp_strings(inputs))
        strings = [value for value, _ in values]
        if any(name in tool for name in RECURSIVE_MCP):
            targets = ((cwd, value) for value, is_path in values if is_path)

    if isinstance(roots, (str, os.PathLike)):
        checked = [command, *strings] if isinstance(command, str) else strings
        for match in checked:
            if "anatomy-lab" in match:
                return blocked("roots", match, f"cannot read roots file {roots}")
        return False, None, ""

    cwd_paths = resolve(os.getcwd(), cwd)
    if inside(cwd_paths, roots):
        return blocked("R1", cwd)

    resolved = {}
    for value in strings:
        if "/" in value or value.startswith((".", "~")):
            if value not in resolved:
                resolved[value] = resolve(cwd, value)
            if inside(resolved[value], roots):
                return blocked("R2", value)
    for base, line, _ in lines:
        if base != cwd:     # after a cd even a bare folder name can be the protected one
            for word in line[1:]:
                for value in (word, *re.split("[=:]", word)):
                    if inside(resolve(base, value), roots):
                        return blocked("R2", value)
    for value in strings:
        if ANATOMY_PATH.search(value):
            return blocked("R3", value)
    if isinstance(command, str) and ANATOMY_PATH.search(command):
        return blocked("R3", command)
    if any(part.startswith("anatomy-lab") for path in cwd_paths for part in path):
        for value in strings:
            if INVENTIONS_PART.search(value):
                return blocked("R4", value)
    for base, value in targets:
        root = ancestor_root(resolve(base, value), roots)
        if root is not None:
            repo = "/" + "/".join(root[:-1])
            target = base if value == "." else value
            return blocked(
                "R5",
                f"{target} is an ancestor of the protected folder in {repo}. "
                "Search a narrower root or add an exclusion "
                "(find -not -path '*/inventions/*' or grep --exclude-dir=inventions).",
            )
    return False, None, ""


def main():
    try:
        payload = json.load(sys.stdin)
    except (ValueError, RecursionError):
        payload = None
    path = os.environ.get("INVENTION_ROOTS_FILE", ROOTS_FILE)
    try:
        roots = load_roots(path)
    except (OSError, UnicodeError):
        roots = path
    try:
        deny, _, reason = decide(payload, roots)
    except Exception as exc:  # noqa: BLE001 - any internal error must deny, never fail open
        deny, reason = True, f"invention-guard internal error ({type(exc).__name__}); {PARSE_REASON}"
    if deny:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
