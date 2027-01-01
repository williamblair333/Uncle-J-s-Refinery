#!/usr/bin/env python3
"""Check what the agent docs say about the munch tools, and about this repo's own scripts, against the code.

CLAUDE.md, AGENTS.md and docs/ROUTING-REFERENCE.md tell every session which tools exist, what their parameters are
and how to read their answers. Three checks:

  call   `search_ast(category=...)` in backticks: the tool exists and takes that parameter (from the live schema)
  name   any `snake_case` name in backticks still occurs in the installed code, comments and docstrings not counted
  fact   an entry in bench/tool-claims.toml: the sentence is still in the doc and the code still backs it
         (package = "repo": the file is one of this repo's own)

Exit 0: every claim holds. 1: a claim is wrong, or a fact needs rereading. 2: could not check (package, server or
document missing, facts file unreadable).
Run it with the interpreter that has the packages: .venv/bin/python scripts/tool_claims.py
"""

import argparse
import ast
import asyncio
import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
DOCS = ("CLAUDE.md", "AGENTS.md", "docs/ROUTING-REFERENCE.md")
FACTS = "bench/tool-claims.toml"
SERVERS = {"jcodemunch-mcp": "jcodemunch_mcp", "jdatamunch-mcp": "jdatamunch_mcp", "jdocmunch-mcp": "jdocmunch_mcp"}
OWN_TOOL_CODE = ("scripts/delegate", "scripts/ask_local", "scripts/memweave")
REPO = "repo"  # a fact's package when the file is this repo's own, path from the root
UNIVERSAL_PARAMS = {"format"}  # accepted by every jcodemunch tool although no schema lists it
SERVER_TIMEOUT = 60
# A jcodemunch server with a new index folder offers 6 tools and hides some parameters; this asks for everything.
ALL_TOOLS = '{"tool_surface": "full", "tool_profile": "full", "disabled_tools": [], "compact_schemas": false}'

SPAN = re.compile(r"`([^`\n]+)`")
CALL = re.compile(r"\b([a-z][a-z0-9_]*)\(((?:[^()]|\([^()]*\))*)\)")
KEYWORD = re.compile(r"\b([a-z][a-z0-9_]*)\s*=(?!=)")
# A path, a file name or a hyphenated name is not a claim about the tools.
NAME = re.compile(r"(?<![\w./-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w/-]|\.\w)")
WORD = re.compile(r"[A-Za-z_]\w*")


class CannotCheck(Exception):
    pass


def package_dir(package: str) -> Path:
    spec = importlib.util.find_spec(package)
    if spec is None or not spec.submodule_search_locations:
        raise CannotCheck(f"{package} is not installed for {sys.executable}")
    return Path(next(iter(spec.submodule_search_locations)))


async def _list_tools(command: str, env: dict) -> dict:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    with open(os.devnull, "w") as quiet:
        async with stdio_client(StdioServerParameters(command=command, env=env), errlog=quiet) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return {tool.name: tool.inputSchema or {} for tool in (await session.list_tools()).tools}


def live_schemas() -> dict[str, dict[str, dict]]:
    """package -> tool -> input schema, asked of the installed servers. They get an empty index folder of their own."""
    schemas = {}
    with tempfile.TemporaryDirectory() as empty:
        (Path(empty) / "config.jsonc").write_text(ALL_TOOLS, encoding="utf-8")
        env = {**os.environ, **{f"{kind}_INDEX_PATH": empty for kind in ("CODE", "DATA", "DOC")}}
        for server, package in SERVERS.items():
            command = Path(sys.executable).parent / server
            if not command.exists():
                raise CannotCheck(f"{command} does not exist")
            try:
                schemas[package] = asyncio.run(asyncio.wait_for(_list_tools(str(command), env), SERVER_TIMEOUT))
            except Exception as error:
                raise CannotCheck(f"{server} did not list its tools: {error!r}") from error
            if not schemas[package]:
                raise CannotCheck(f"{server} listed no tools")
    return schemas


def code_words(source: str) -> set[str]:
    """Names and words inside strings. Comments and docstrings are left out: they mention keys that are gone."""
    words = set()
    tree = ast.parse(source)
    docstrings = {id(node.value) for node in ast.walk(tree)
                  if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str) and id(node) not in docstrings:
                words.update(WORD.findall(node.value))
        for field in ("id", "attr", "arg", "name"):
            if isinstance(value := getattr(node, field, None), str):
                words.add(value.rpartition(".")[2])
    return words


def installed_words(root: Path) -> set[str]:
    folders = [package_dir(package) for package in SERVERS.values()] + [root / folder for folder in OWN_TOOL_CODE]
    words = set()
    for folder in folders:
        for path in folder.rglob("*.py"):
            words |= code_words(path.read_text(encoding="utf-8", errors="replace"))
    return words


def check_doc(doc: str, text: str, tools: dict[str, set[str]], words: set[str]) -> list[str]:
    """tools: name -> parameters, merged over servers that share a tool name."""
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        for span in SPAN.findall(line):
            for tool, arguments in CALL.findall(span):
                if tool not in tools:
                    continue  # an unknown snake_case name is caught below; `print(x)` is not a claim
                for keyword in KEYWORD.findall(arguments):
                    if keyword not in tools[tool] | UNIVERSAL_PARAMS:
                        problems.append(f"{doc}:{number} call {tool} has no parameter {keyword}")
            for name in NAME.findall(span):
                if name not in words and name not in tools:
                    problems.append(f"{doc}:{number} name {name} is not in the installed code")
    return problems


def flat(text: str) -> str:
    return " ".join(text.split())


def check_fact(fact: dict, docs: dict[str, str], schemas: dict, read_module) -> list[str]:
    where = f"{FACTS} [{fact['id']}]"
    problems = []
    if flat(fact["says"]) not in flat(docs[fact["doc"]]):
        problems.append(f"{where} {fact['doc']} no longer says: {fact['says']!r}. Update or remove the entry")
    package = fact["package"]
    if "tool" in fact:
        schema = schemas[package].get(fact["tool"])
        if schema is None:
            return problems + [f"{where} {package} has no tool {fact['tool']}"]
        param = schema.get("properties", {}).get(fact["param"])
        if param is None:
            problems.append(f"{where} {fact['tool']} has no parameter {fact['param']}")
        elif "default" in fact and param.get("default") != fact["default"]:
            problems.append(f"{where} default of {fact['tool']}.{fact['param']} is {param.get('default')!r}, "
                            f"the doc says {fact['default']!r}")
        if fact.get("required") and fact["param"] not in schema.get("required", []):
            problems.append(f"{where} {fact['tool']}.{fact['param']} is not required")
    for present, patterns in ((True, fact.get("code", [])), (False, fact.get("not_code", []))):
        source = read_module(package, fact["file"]) if patterns else ""
        if source is None:
            problems.append(f"{where} {package}/{fact['file']} is gone: reread the code, then fix the doc or the entry")
            break
        for pattern in patterns:
            if bool(re.search(pattern, source, re.MULTILINE)) != present:
                verb = "no longer has" if present else "now has"
                problems.append(f"{where} {package}/{fact['file']} {verb} /{pattern}/: reread the code, then fix the "
                                f"doc or the entry")
    return problems


def load_facts(path: Path) -> list[dict]:
    facts = tomllib.loads(path.read_text(encoding="utf-8")).get("fact", [])
    seen = set()
    for fact in facts:
        if missing := {"id", "doc", "says", "package"} - fact.keys():
            raise ValueError(f"{path}: {fact.get('id', '?')} lacks {sorted(missing)}")
        if not ({"tool", "param"} <= fact.keys() or ("file" in fact and (fact.get("code") or fact.get("not_code")))):
            raise ValueError(f"{path}: {fact['id']} checks nothing: give tool and param, or file and code")
        if fact["id"] in seen:
            raise ValueError(f"{path}: {fact['id']} is there twice")
        seen.add(fact["id"])
    return facts


def read_installed(package: str, name: str) -> str | None:
    path = (ROOT if package == REPO else package_dir(package)) / name
    return path.read_text(encoding="utf-8") if path.is_file() else None


def check(root: Path) -> list[str]:
    schemas = live_schemas()
    tools: dict[str, set[str]] = {}
    for listed in schemas.values():
        for tool, schema in listed.items():
            tools.setdefault(tool, set()).update(schema.get("properties", {}))
    docs = {doc: (root / doc).read_text(encoding="utf-8") for doc in DOCS}
    words = installed_words(root)
    problems = [problem for doc, text in docs.items() for problem in check_doc(doc, text, tools, words)]
    for fact in load_facts(root / FACTS):
        if fact["doc"] not in docs:  # a document whose facts are checked, but not every name in it, such as README.md
            docs[fact["doc"]] = (root / fact["doc"]).read_text(encoding="utf-8")
        problems += check_fact(fact, docs, schemas, read_installed)
    return problems


def main() -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    try:
        problems = check(ROOT)
    except (CannotCheck, OSError, ValueError) as error:
        print(f"tool-claims: could not check: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    print(f"tool-claims: {len(problems)} wrong" if problems else "tool-claims: ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
