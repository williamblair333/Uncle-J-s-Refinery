#!/usr/bin/env python3
"""Checker for per-project STANDARDS.md ("the expert bar").

Finds the first ```yaml block in STANDARDS.md containing a `standards` key,
validates that items have required fields and truthful evidence, and produces
a concise session-start summary.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None


STACK = Path(__file__).resolve().parents[2]
SWITCHED = "STANDARDS_CHECK_SWITCHED"  # set for the second python, so there is never a third


class StandardsError(Exception):
    """Raised when STANDARDS.md cannot be loaded or parsed."""


def _has_just_recipe(project: Path, recipe: str) -> bool:
    if not recipe:
        return False
    for name in ("justfile", "Justfile"):
        jf = project / name
        if jf.is_file():
            try:
                content = jf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in content.splitlines():
                if (
                    line.startswith(f"{recipe} ")
                    or line.startswith(f"{recipe}*")
                    or line.startswith(f"{recipe}:")
                ):
                    return True
    return False


def _evidence_ok(project: Path, ev: str) -> bool:
    """Evidence is a path or `just <recipe>`, optionally followed by notes.

    The leading token is the claim; text after it ("games/qa/instant.toml; siege and
    towns done") is commentary. A bare leading word ("tests cover it") is prose, not a
    path, even when a directory of that name exists, so it needs a `/` or a `.`.
    A recipe may stand in backticks, as Markdown writes it.
    """
    ev = re.sub(r"^`(just [^`]+)`", r"\1 ", ev)
    if ev.startswith("just "):
        rest = ev[len("just "):].strip()
        return bool(rest) and _has_just_recipe(project, rest.split()[0].rstrip(";,:"))
    try:
        if (project / ev).exists():
            return True
    except OSError:
        pass  # a sentence longer than a file name may be
    lead = ev.split()[0].strip("`").rstrip(";,:")
    return ("/" in lead or "." in lead) and (project / lead).exists()


def _evidence_problem(ev: object) -> str:
    """What's wrong with evidence _evidence_ok refused: it names something missing, or names nothing."""
    text = " ".join(ev.split()) if isinstance(ev, str) else ""
    if not text:
        return "no evidence given"
    short = text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0] + "…"
    lead = text.split()[0].strip("`").rstrip(";,:")
    if lead == "just" or "/" in lead or "." in lead:
        return f"false claim — evidence {short} not found"
    return f'evidence must start with a repo file or `just <recipe>`, then notes; it says "{short}"'


def load(project: Path | str) -> dict:
    if yaml is None:
        raise StandardsError(f"{sys.executable} has no PyYAML; run install.sh in {STACK}")

    project_path = Path(project)
    standards_file = project_path / "STANDARDS.md"
    if not standards_file.exists():
        raise StandardsError(f"no STANDARDS.md in {project_path}")

    try:
        text = standards_file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise StandardsError(f"cannot read STANDARDS.md: {exc}") from exc

    blocks = list(re.finditer(r"```ya?ml\r?\n(.*?)```", text, re.S))
    if not blocks:
        raise StandardsError("STANDARDS.md has no ```yaml block")

    for block in blocks:
        try:
            data = yaml.safe_load(block[1])
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f"line {text.count(chr(10), 0, block.start(1)) + mark.line + 1}: " if mark else ""
            what = getattr(exc, "problem", None) or str(exc)
            if "mapping values" in what:  # by far the usual one: `evidence: tried it: works`
                what += '; put the value in double quotes, it has a ": " inside'
            raise StandardsError(f"YAML parse error, {where}{what}") from exc
        if isinstance(data, dict) and "standards" in data:
            standards_list = data.get("standards")
            if not isinstance(standards_list, list):
                raise StandardsError("`standards` key must be a list")
            phase = data.get("phase")
            ideas = data.get("ideas") if "ideas" in data else []
            return {
                "phase": str(phase) if phase is not None else None,
                "standards": standards_list,
                "ideas": ideas,
            }

    raise StandardsError("STANDARDS.md has no ```yaml block containing a `standards` key")


def validate(data: dict, project: Path | str) -> list[str]:
    project_path = Path(project)
    problems: list[str] = []
    standards = data.get("standards") if isinstance(data, dict) else None
    if not isinstance(standards, list):
        return ["missing or invalid standards list"]

    valid_statuses = {"open", "partial", "done", "n/a"}

    for idx, item in enumerate(standards):
        if not isinstance(item, dict):
            problems.append(f"item {idx}: not a mapping")
            continue

        item_id = item.get("id")
        item_label = f"'{item_id}'" if item_id else f"at index {idx}"

        for field in ("id", "bar", "status"):
            if field not in item or item[field] is None:
                problems.append(f"item {item_label}: missing required field '{field}'")

        status = item.get("status")
        if status is not None:
            if status not in valid_statuses:
                problems.append(
                    f"item {item_label}: invalid status '{status}' (must be open, partial, done, n/a)"
                )
            elif status in {"done", "partial"}:
                ev = item.get("evidence")
                valid_evidence = (isinstance(ev, str) and bool(ev.strip())
                                  and _evidence_ok(project_path, ev.strip()))

                if not valid_evidence:
                    id_name = item_id if item_id else item_label
                    problems.append(f"{id_name}: {_evidence_problem(ev)}")

    ideas = data.get("ideas") if isinstance(data, dict) and "ideas" in data else []
    if not isinstance(ideas, list):
        problems.append("`ideas` must be a list")
    else:
        valid_idea_statuses = {"untested", "testing", "paid-off", "dropped"}
        for idx, item in enumerate(ideas):
            if not isinstance(item, dict):
                problems.append(f"idea item {idx}: not a mapping")
                continue

            item_id = item.get("id")
            item_label = f"'{item_id}'" if item_id else f"at index {idx}"

            for field in ("id", "idea", "from", "test", "kill"):
                if field not in item or item[field] is None:
                    problems.append(f"idea {item_label}: missing required field '{field}'")

            status = item.get("status")
            if status is not None and status not in valid_idea_statuses:
                problems.append(
                    f"idea {item_label}: invalid status '{status}' (must be untested, testing, paid-off, dropped)"
                )

    return problems


def summary(project: Path | str, top: int = 5) -> str:
    project_path = Path(project)
    standards_path = project_path / "STANDARDS.md"
    if not standards_path.exists():
        return "standards: no STANDARDS.md — run the expert-bar skill to write the expert bar for this project's domain"

    try:
        data = load(project_path)
    except StandardsError as exc:
        reason = str(exc).splitlines()[0] if str(exc).splitlines() else "unknown error"
        return f"standards: cannot parse STANDARDS.md — {reason}"

    standards = data.get("standards") or []
    m_total = len(standards)
    n_open = sum(1 for s in standards if isinstance(s, dict) and s.get("status") in {"open", "partial"})

    problems = validate(data, project_path)
    if problems:
        first = next((p for p in problems if "false claim" in p), problems[0])
        count = len(problems)
        count_str = f"{count} problem" if count == 1 else f"{count} problems"
        first_line = f"standards: {count_str} — {first}"
    else:
        phase = data.get("phase")
        if phase:
            first_line = f"standards: {n_open} open of {m_total} (phase: {phase})"
        else:
            first_line = f"standards: {n_open} open of {m_total}"

        ideas = data.get("ideas")
        if isinstance(ideas, list):
            n_untested = sum(
                1
                for i in ideas
                if isinstance(i, dict) and i.get("status") in {None, "untested"}
            )
            if n_untested > 0:
                suffix = "idea untested" if n_untested == 1 else "ideas untested"
                first_line += f" · {n_untested} {suffix}"

    gap_lines: list[str] = []
    for item in standards:
        if isinstance(item, dict) and item.get("status") in {"open", "partial"}:
            gap_lines.append(f"  - {item.get('id')} [{item.get('status')}]: {item.get('bar')}")
            if len(gap_lines) == top:
                break

    lines = [first_line] + gap_lines
    if gap_lines and data.get("phase"):
        # mtw2, 2026-11-01: the gaps were printed, but the session took the handoff's item 1
        # without checking it against the phase or the project's no-clicks-first rule.
        lines.append("  before the handoff's next item: say which gap it moves and whether this "
                     "phase allows it; an earlier phase's open failures and the project's ordering "
                     "rules come first")
    return "\n".join(lines)


def oneline(project: Path | str, top: int = 3) -> str:
    """The SessionStart form of summary(): one line, top gap ids, and the command for the full list.

    q63 item 5: the multi-line summary cost ~1 KB in 88% of sessions (#564). The gap descriptions and the
    mtw2 ordering rule (2026-11-01) stay one command away; the rule's ask stays in the line.
    """
    project_path = Path(project).resolve()
    first, *rest = summary(project_path, top=top).splitlines() or [""]
    ids = [ln.strip()[2:].split(" [", 1)[0] for ln in rest if ln.startswith("  - ")]
    if not ids:
        return first
    command = f"python3 {shlex.quote(str(Path(__file__).resolve()))} --all {shlex.quote(str(project_path))}"
    return (f"{first} · top gaps: {', '.join(ids)} · say which gap your next item moves"
            f" · full list: {command}")


def _python_with_yaml() -> str | None:
    """The stack's own python, if it can import yaml: this checkout's venv, then the main checkout's.

    The hook and the printed commands call plain python3, which often has no PyYAML. This is
    scripts/lib/pick_python.sh in Python, because Git Bash paths are no use to a Windows python.
    """
    roots = [STACK]
    try:
        common = subprocess.run(["git", "-C", str(STACK), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=10)
        if common.returncode == 0:
            roots.append(Path(common.stdout.strip()).parent)
    except (OSError, subprocess.SubprocessError):
        pass  # no git: only this checkout is left to try
    for root in roots:
        for name in ("Scripts/python.exe", "bin/python", "bin/python3"):
            python = root / ".venv" / name
            try:
                if subprocess.run([str(python), "-I", "-c", "import yaml"], capture_output=True, timeout=20).returncode == 0:
                    return str(python)
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", default=".", help="project directory")
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate standards and exit nonzero on failure",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="print summary (default)",
    )
    parser.add_argument("--all", action="store_true", help="summary listing every open gap, not the top 5")
    parser.add_argument("--oneline", action="store_true",
                        help="one line: counts, top 3 gap ids and the command for the full list (SessionStart)")
    args = parser.parse_args()

    project = Path(args.project).resolve()
    if args.check:
        try:
            data = load(project)
        except StandardsError as exc:
            print(f"standards: cannot load STANDARDS.md — {exc}", file=sys.stderr)
            return 2
        problems = validate(data, project)
        if problems:
            for p in problems:
                print(p)
            return 1
        return 0
    elif args.oneline:
        print(oneline(project))
        return 0
    else:
        print(summary(project, top=None if args.all else 5))
        return 0


if __name__ == "__main__":
    if yaml is None and not os.environ.get(SWITCHED) and (stack_python := _python_with_yaml()):
        try:
            code = subprocess.run([stack_python, __file__, *sys.argv[1:]], env={**os.environ, SWITCHED: "1"}).returncode
        except OSError:
            code = -1
        if code >= 0:  # it didn't start or was killed: say what's missing instead
            sys.exit(code)
    sys.exit(main())
