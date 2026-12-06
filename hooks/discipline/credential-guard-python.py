"""Classify root-home mentions before the Bash guard scans for credential paths."""

import ast
import io
import re
import shlex
import sys
import tokenize


ROOT_PATH = re.compile(r"""(?<![\w/.$-])(?:/root|~root)(?![\w-])(?:/[^\s"'\x60|:;&<>(),\[\]{}]*)?""")
ROOT_START = re.compile(r"^(?:/root|~root)(?![\w-])")
INLINE = re.compile(
    r"""[ \t]*python(?:3)?(?:[ \t]+-I)?[ \t]+-c[ \t]+(?:'([^']*)'|"([^"$`\\]*)")[ \t]*\n?"""
)
HEREDOC = re.compile(
    r"""[ \t]*python(?:3)?(?:[ \t]+-I)?(?:[ \t]+-)?[ \t]*<<[ \t]*(?P<quote>['"]?)"""
    r"(?P<delimiter>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)[ \t]*"
)
SHELL_TOKEN = re.compile(r"""(?:'[^']*'|"(?:\\.|[^"\\])*"|\\[^\n]|[^\s'"\\;&|<>()#`])+|&&|\|\||>>|<<|[;&|<>\n]""")
QUOTED_WORD = re.compile(r""""(?:\\.|[^"\\])*"|'[^']*'""")
SEPARATORS = {"&&", "||", ";", "|", "\n"}
REDIRECTS = {">", ">>", "<"}


def python_source(command):
    inline = INLINE.fullmatch(command)
    if inline:
        group = inline.lastindex
        return inline[group], inline.start(group)

    header, newline, body = command.partition("\n")
    heredoc = HEREDOC.fullmatch(header)
    if not newline or not heredoc:
        return None
    lines = body.split("\n")
    end = lines.index(heredoc["delimiter"])
    if any(line.strip(" \t") for line in lines[end + 1:]):
        return None
    source = "".join(line + "\n" for line in lines[:end])
    if not heredoc["quote"] and any(char in source for char in "$`\\"):
        return None
    return source, len(header) + 1


def qualified_name(node, aliases):
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return qualified_name(node.value, aliases) + "." + node.attr
    return ""


def accesses_root(tree):
    path_constructors = {"Path", "PurePath", "pathlib.Path", "pathlib.PurePath"}
    aliases = {}
    assignments = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                prefix = node.module + "." if isinstance(node, ast.ImportFrom) and node.module else ""
                aliases[item.asname or item.name.split(".")[0]] = prefix + (
                    item.name if item.asname or prefix else item.name.split(".")[0]
                )
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            assignments.extend((target.id, node.value) for target in targets if isinstance(target, ast.Name))

    def is_path_call(name):
        return name in path_constructors or name in {"open", "io.open", "glob"} or (
            name.split(".")[0] in {"os", "shutil", "glob", "subprocess"} and "." in name
        )

    # Keep every possible assignment so a later overwrite cannot hide an earlier access.
    root_names = set()
    path_names = set()

    def is_path_object(node):
        if isinstance(node, ast.Name):
            return node.id in path_names
        if isinstance(node, ast.Call):
            return qualified_name(node.func, aliases) in path_constructors or is_path_method(node.func)
        return False

    def is_path_method(func):
        return isinstance(func, ast.Attribute) and is_path_object(func.value)

    def has_root(node):
        if isinstance(node, ast.Constant):
            value = node.value
            if isinstance(value, bytes):
                value = value.decode(errors="replace")
            return isinstance(value, str) and bool(ROOT_START.match(value))
        if isinstance(node, ast.Name):
            return node.id in root_names
        if isinstance(node, ast.JoinedStr):
            return any(
                ROOT_PATH.search(part.value) if isinstance(part, ast.Constant)
                else has_root(part.value)
                for part in node.values
            )
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(map(has_root, node.elts))
        if isinstance(node, ast.Starred):
            return has_root(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return has_root(node.left)
        if isinstance(node, ast.Call):
            name = qualified_name(node.func, aliases)
            if name == "os.path.join" or name in path_constructors:
                return any(map(has_root, node.args)) or (
                    len(node.args) >= 2
                    and all(isinstance(arg, ast.Constant) for arg in node.args[:2])
                    and [arg.value for arg in node.args[:2]] == ["/", "root"]
                )
        return False

    while True:
        previous = len(root_names) + len(path_names) + len(aliases)
        for name, value in assignments:
            if has_root(value):
                root_names.add(name)
            if is_path_object(value):
                path_names.add(name)
            target = qualified_name(value, aliases)
            if is_path_call(target) and name not in aliases:
                aliases[name] = target
        if len(root_names) + len(path_names) + len(aliases) == previous:
            break

    return any(
        (is_path_call(qualified_name(node.func, aliases)) or is_path_method(node.func))
        and (any(map(has_root, node.args)) or any(has_root(kw.value) for kw in node.keywords)
             or has_root(node))
        for node in ast.walk(tree) if isinstance(node, ast.Call)
    )


def mask_python(command, source, offset):
    if "\r" in source:
        return command
    raw = source.encode()
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    if encoding != "utf-8":
        return command
    if accesses_root(ast.parse(source)):
        return command + "\n/root\n"

    spans = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if tokenize.tok_name[token.type] in {"STRING", "COMMENT", "FSTRING_MIDDLE"}:
            spans.append((token.start, token.end))
    starts = [0]
    for line in source.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    for (row, col), (end_row, end_col) in reversed(spans):
        start = offset + starts[row - 1] + col
        end = offset + starts[end_row - 1] + end_col
        command = command[:start] + ROOT_PATH.sub("", command[start:end]) + command[end:]
    return command


def prose_positions(words):
    if words[:2] in (["git", "commit"], ["git", "tag"]):
        consume = False
        for index, word in enumerate(words[2:], 2):
            if consume:
                consume = False
                continue
            if word == "--":
                break
            if word in {"-m", "--message"} or re.fullmatch(r"-[aqs]*m", word):
                if index + 1 < len(words):
                    yield index + 1
                consume = True
            elif word.startswith("--message=") or re.match(r"^-[aqs]*m.+", word):
                yield index
            elif word in {"-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message",
                          "-t", "--template", "--author", "--date", "-u", "--cleanup",
                          "--trailer", "-U", "--local-user", "--format"}:
                consume = True
            elif word.startswith("-") and not (
                re.fullmatch(r"-[aqsvenSoip]+", word)
                or word in {"--amend", "--no-edit", "--signoff", "--quiet", "--allow-empty",
                            "--no-verify", "--all", "--annotate", "--sign", "--force"}
                or (word.startswith("--") and "=" in word)
            ):
                break
            elif not word.startswith("-"):
                break
    elif words and words[0] in {"grep", "rg", "egrep", "fgrep"}:
        # Stop at unknown flags because they may consume the next argument.
        explicit_pattern = False
        operands = []
        short_flags = "EFGinrRHhIlLcvwxsqoaUz"
        if words[0] == "rg":
            short_flags = short_flags.replace("r", "").replace("g", "").replace("E", "")
        index = 1
        while index < len(words):
            word = words[index]
            if word == "--":
                operands.extend(range(index + 1, len(words)))
                break
            if operands and word != "-" and word.startswith("-"):
                return
            if word in {"-e", "--regexp", "-f", "--file"}:
                index += 1
                if index == len(words):
                    return
                explicit_pattern = True
                if word in {"-e", "--regexp"}:
                    yield index
            elif word.startswith(("-e", "--regexp=")):
                explicit_pattern = True
                yield index
            elif word.startswith(("-f", "--file=")):
                explicit_pattern = True
            elif word != "-" and word.startswith("-"):
                if not re.fullmatch(f"-[{short_flags}]+", word):
                    return
            else:
                operands.append(index)
            index += 1
        if operands and not explicit_pattern:
            yield operands[0]
    elif words and words[0] in {"echo", "printf"}:
        yield from range(1, len(words))


def mask_shell(command):
    replacements = []
    words = []
    locations = []
    redirect = False

    def collect(separator=None):
        if separator == "|" and words and words[0] in {"echo", "printf"}:
            return
        for index in prose_positions(words):
            start, end = locations[index]
            raw = command[start:end]
            if words[0] in {"echo", "printf"} and not QUOTED_WORD.fullmatch(raw):
                continue
            replacements.append((start, end))

    position = 0
    while position < len(command):
        if command[position] in " \t":
            position += 1
            continue
        token = SHELL_TOKEN.match(command, position)
        if not token:
            return command
        position = token.end()
        raw = token[0]
        if raw in SEPARATORS:
            if redirect:
                return command
            collect(raw)
            words.clear()
            locations.clear()
        elif raw in REDIRECTS:
            if redirect:
                return command
            redirect = True
        else:
            if raw in {"<<", "&"} or any(
                part[0][0] != "'" and any(char in part[0] for char in "$`")
                for part in re.finditer(r"""'[^']*'|"(?:\\.|[^"\\])*"|[^'"]+""", raw)
            ):
                return command
            value, = shlex.split(raw)
            if redirect:
                redirect = False
            else:
                words.append(value)
                locations.append(token.span())
    if redirect:
        return command
    collect()
    for start, end in sorted(set(replacements), reverse=True):
        command = command[:start] + ROOT_PATH.sub("", command[start:end]) + command[end:]
    return command


if __name__ == "__main__":
    command = sys.stdin.read()
    try:
        python = python_source(command)
        checked = mask_python(command, *python) if python is not None else mask_shell(command)
    except (SyntaxError, tokenize.TokenError, ValueError):
        checked = command
    sys.stdout.write(checked)
