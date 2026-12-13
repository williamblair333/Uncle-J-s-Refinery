#!/usr/bin/env python
"""Export Claude session transcripts (~/.claude/projects/<project>/*.jsonl) to
per-session markdown for memweave to index.

Keeps the *conversation* — human prompts + assistant prose — and drops the
mechanical traffic (tool_use / tool_result / thinking blocks, metadata event
types) plus injected <system-reminder> spans. That noise is exactly what made
the old mempalace transcript-mining near-duplicate garbage (recall ~0); memweave
indexes the cleaned signal instead.

Pure functions (extract_text / strip_system_reminders / iter_turns /
render_markdown) are stdlib-only and unit-tested. I/O is in export_project / main.

Usage (bounded slice first — prove on real data before the full load):
  .venv-memweave/bin/python scripts/memweave/export_transcripts.py \
      --project -opt-proj-Uncle-J-s-Refinery --limit 30
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECTS_ROOT = Path(os.path.expanduser("~/.claude/projects"))
# NB: must NOT live under a dir literally named ".memweave" — memweave's
# list_memory_files() skips any path with ".memweave" in its parts (its internal
# index dir), which would exclude every memory file. Hence ~/.uncle-j-memory.
DEFAULT_WORKSPACE = Path(os.path.expanduser("~/.uncle-j-memory"))
EXCLUDE_FILE = Path(__file__).resolve().parents[2] / "config" / "memweave-exclude-projects.txt"
LOCAL_ONLY_FILE = EXCLUDE_FILE.with_name("memweave-local-only-roots.txt")

_SYS_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)

# When a skill is invoked, the harness injects the skill's full body as a
# user-role turn whose first line is this literal prefix. It's harness traffic,
# not conversation — and stale/superseded skill copies (e.g. an old skill that
# still referenced mempalace) otherwise flood prior-art search with near-dup
# noise, the same failure mode that tanked the old mempalace mining. Drop it like
# a system-reminder. NB: this is a harness convention, not a stable API — if a
# future Claude Code release rewords the header, this filter quietly no-ops back
# to today's behavior (a guard test pins the keep-real-prose side).
_SKILL_BODY_PREFIX = "Base directory for this skill:"

# Clean-room wall (global-skills/clean-room-rebuild): a session whose working
# directory sits under a directory holding this marker is an Investigator
# session. Its transcript never enters the shared store, because an Implementer's
# memory_search would otherwise surface decompiled findings across the wall.
# Checked per session from the transcript's own `cwd` fields, so it holds even
# when the Investigator forgot to run under its separate CLAUDE_CONFIG_DIR.
INVESTIGATOR_MARKER = ".clean-room-investigator"


def is_skill_body(text: str) -> bool:
    """True when a turn's text is a harness skill-body injection, not conversation."""
    return text.lstrip().startswith(_SKILL_BODY_PREFIX)


def strip_system_reminders(text: str) -> str:
    """Remove injected <system-reminder>…</system-reminder> spans (harness context,
    not conversation). Collapses the whitespace they leave behind."""
    cleaned = _SYS_REMINDER_RE.sub("", text)
    # Tidy up blank-line runs left by removed spans.
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def extract_text(content) -> str:
    """Human-readable text from a message 'content'. str → the string; list → only
    'text' blocks joined (drops thinking / tool_use / tool_result / images).
    System-reminder spans are stripped. Returns '' when nothing visible remains."""
    if isinstance(content, str):
        return strip_system_reminders(content)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = strip_system_reminders(block.get("text") or "")
                if t:
                    parts.append(t)
        return "\n\n".join(parts)
    return ""


def iter_turns(lines) -> list[tuple[str, str]]:
    """Parse jsonl transcript lines → [(role, text)] for user/assistant messages
    that carry real text. Skips metadata event types, malformed lines, and turns
    whose only content was tool traffic, a system-reminder, or a skill-body
    injection."""
    turns: list[tuple[str, str]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(d, dict) or d.get("type") not in ("user", "assistant"):
            continue
        msg = d.get("message")
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue
        text = extract_text(msg.get("content"))
        if not text:
            continue
        if role == "user" and is_skill_body(text):
            continue
        turns.append((role, text))
    return turns


def is_investigator_session(lines) -> bool:
    """True when any turn ran under a directory holding INVESTIGATOR_MARKER.

    Every distinct `cwd` counts, not just the first: a session that cd's into
    the investigator workspace midway carries its content all the same."""
    cwds = set()
    for line in lines:
        if '"cwd"' not in line:
            continue
        try:
            rec = json.loads(line)
        except (ValueError, TypeError, RecursionError):
            continue
        cwd = rec.get("cwd") if isinstance(rec, dict) else None
        if isinstance(cwd, str) and cwd:
            cwds.add(cwd)
    for cwd in cwds:
        path = Path(cwd)
        if any((d / INVESTIGATOR_MARKER).exists() for d in (path, *path.parents)):
            return True
    return False


def _input_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _input_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _input_strings(item)


def is_local_only_session(lines, roots, prefixes) -> bool:
    """Check recorded working directories and assistant tool inputs."""
    prefixes = tuple(prefixes)
    root_patterns = [
        re.compile(re.escape(str(root)) + ("" if str(root) == "/" else r"(?![A-Za-z0-9._+-])"))
        for root in roots
    ]
    parseable = False
    for line in lines:
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        parseable = True
        if not isinstance(entry, dict):
            continue
        cwd = entry.get("cwd")
        if isinstance(cwd, str) and cwd:
            path = Path(os.path.normpath(cwd))
            if any(path.is_relative_to(root) for root in roots):
                return True
            if cwd.startswith(prefixes) or str(path).startswith(prefixes):
                return True

        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        if entry.get("type") != "assistant" and message.get("role") != "assistant":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            for value in _input_strings(block.get("input")):
                if any(prefix in value for prefix in prefixes):
                    return True
                if any(pattern.search(value) for pattern in root_patterns):
                    return True
    return not parseable


def render_markdown(session_id, turns, *, project=None, date_iso=None) -> str:
    """Render turns as a markdown memory doc. Empty turns → '' (caller skips)."""
    if not turns:
        return ""
    head = [f"# Session {session_id}"]
    meta = []
    if project:
        meta.append(f"project: {project}")
    if date_iso:
        meta.append(f"date: {date_iso}")
    if meta:
        head.append("_" + " · ".join(meta) + "_")
    body = []
    for role, text in turns:
        label = "User" if role == "user" else "Assistant"
        body.append(f"## {label}\n\n{text}")
    return "\n\n".join(head) + "\n\n" + "\n\n".join(body) + "\n"


class ProjectExclusionError(Exception):
    """An exclusion policy prevents export."""


def load_excluded_projects(path=EXCLUDE_FILE) -> set[str]:
    """Read excluded Claude Code project directory names."""
    if path is EXCLUDE_FILE:
        path = os.environ.get("MEMWEAVE_EXCLUDE_FILE", path)
    path = Path(path).expanduser()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ProjectExclusionError(f"cannot read project exclusion file {path}: {exc}") from exc
    names = (line.partition("#")[0].strip() for line in lines)
    return {name for name in names if name}


def load_local_only_paths() -> tuple[set[Path], tuple[str, ...]]:
    path = Path(os.environ.get("MEMWEAVE_LOCAL_ONLY_FILE", LOCAL_ONLY_FILE)).expanduser()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ProjectExclusionError(f"cannot read local-only file {path}: {exc}") from exc

    roots = set()
    for line in lines:
        entry = line.partition("#")[0].strip()
        if not entry:
            continue
        root = Path(os.path.abspath(Path(entry).expanduser()))
        try:
            if stat.S_ISREG(root.stat().st_mode):
                continue
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError as exc:
            raise ProjectExclusionError(f"cannot inspect local-only path {root}: {exc}") from exc
        roots.add(root)

    worktrees = Path(os.environ.get("WORKTREES", "/opt/proj/worktrees")).expanduser()
    prefixes = tuple(str(worktrees / root.name) for root in sorted(roots))
    return roots, prefixes


def is_excluded(name: str, excluded: set[str]) -> bool:
    # Claude Code flattens paths, so this can also exclude a sibling named
    # entry + "-something". Over-excluding is the safe direction.
    return any(name == entry or name.startswith(entry + "-") for entry in excluded)


def export_project(project, *, projects_root=PROJECTS_ROOT, out_workspace=DEFAULT_WORKSPACE,
                   limit=None, min_chars=200):
    """Export one project's transcripts unless the project is excluded."""
    excluded = load_excluded_projects()
    proj_dir = Path(projects_root).expanduser() / project
    if is_excluded(proj_dir.name, excluded) or is_excluded(proj_dir.resolve().name, excluded):
        raise ProjectExclusionError(f"project {project!r} is excluded from shared memory")
    return _export_project(project, proj_dir, out_workspace, limit, min_chars,
                           *load_local_only_paths())


def _export_project(project, proj_dir, out_workspace, limit, min_chars, roots, prefixes):
    """Export newest first and return counts for written, small, empty, and failed."""
    if not proj_dir.is_dir():
        raise FileNotFoundError(f"project transcript dir not found: {proj_dir}")
    failed = 0
    transcripts = []
    for tp in proj_dir.glob("*.jsonl"):
        try:
            transcripts.append((tp.stat().st_mtime, tp))
        except OSError as exc:
            print(f"export_transcripts: FAILED {tp.name}: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            failed += 1
    transcripts.sort(key=lambda item: item[0], reverse=True)
    if limit is not None:
        transcripts = transcripts[:limit]

    mem_dir = Path(out_workspace).expanduser() / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)

    written = skipped_small = skipped_empty = excluded = local_only = 0
    for mtime, tp in transcripts:
        try:
            # encoding= is NOT redundant, however much it looks it on Linux.
            # Claude writes these transcripts as UTF-8, but Python picks the
            # locale encoding when none is given — cp1252 on Windows. Decoding
            # UTF-8 as cp1252 with errors="replace" does not fail loudly; it
            # quietly substitutes U+FFFD for every byte it cannot map, and the
            # corrupted text is what gets rendered into the corpus. The write
            # below then dies trying to encode that same U+FFFD back to cp1252.
            # The crash was the visible half of the bug; the silent mojibake was
            # the dangerous half. errors="replace" is kept only for genuinely
            # malformed bytes, which is what it was meant for.
            raw = tp.read_text(encoding="utf-8", errors="replace")
            lines = raw.splitlines()
            out_path = mem_dir / f"{tp.stem}.md"
            if is_investigator_session(lines):
                # Also drop a doc exported before the marker existed.
                out_path.unlink(missing_ok=True)
                excluded += 1
                continue
            if is_local_only_session(lines, roots, prefixes):
                out_path.unlink(missing_ok=True)
                local_only += 1
                continue
            turns = iter_turns(lines)
            date_iso = datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%d")
            md = render_markdown(tp.stem, turns, project=project, date_iso=date_iso)
            if not md or len(md) < min_chars:
                # Too-small/empty after filtering. Remove any stale .md left by a prior
                # export so a newly-tightened filter (e.g. skill-body stripping that
                # shrinks a session below min_chars) actually sheds the old, larger doc
                # instead of leaving it behind. export stays authoritative over the store.
                out_path.unlink(missing_ok=True)
                if not md:
                    skipped_empty += 1
                else:
                    skipped_small += 1
                continue
            out_path.write_text(md, encoding="utf-8")
            written += 1
        except Exception as exc:
            # One unreadable transcript used to abort the whole run: the raise
            # escaped export_project into main(), so every transcript after it in
            # the loop — and under --all-projects, every remaining project — was
            # never exported at all. Contain the blast radius to the one file.
            #
            # Deliberately loud. A bare `continue` here would trade a crash for a
            # silently partial corpus, and nothing downstream would notice: the
            # healthcheck measures index *freshness*, not completeness. The
            # counter is surfaced in the summary and forces a non-zero exit.
            print(f"export_transcripts: FAILED {tp.name}: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            failed += 1
    if excluded:
        print(f"export_transcripts: excluded {excluded} clean-room investigator "
              f"session(s) in {project}")
    if local_only:
        print(f"export_transcripts: excluded {local_only} local-only session(s) in {project}")
    return written, skipped_small, skipped_empty, failed


def _purge_excluded_docs(mem_dir, excluded):
    """Remove stale exports based on the metadata immediately below the title."""
    try:
        docs = list(mem_dir.iterdir())
    except FileNotFoundError:
        return 0
    except OSError as exc:
        raise ProjectExclusionError(f"cannot scan memory directory {mem_dir}: {exc}") from exc

    removed = 0
    for doc in docs:
        if doc.suffix != ".md" or not doc.is_file():
            continue
        try:
            with doc.open(encoding="utf-8", errors="replace") as stream:
                title = stream.readline()
                separator = stream.readline()
                metadata = stream.readline().rstrip("\n")
            if not title.startswith("# Session ") or separator != "\n":
                continue
            if not metadata.startswith("_project: ") or not metadata.endswith("_"):
                continue
            project = metadata[len("_project: "):-1].partition(" · date: ")[0]
            if is_excluded(project, excluded):
                doc.unlink(missing_ok=True)
                removed += 1
        except OSError as exc:
            raise ProjectExclusionError(f"cannot check or remove memory doc {doc}: {exc}") from exc
    return removed


def export_all_projects(*, projects_root=PROJECTS_ROOT, out_workspace=DEFAULT_WORKSPACE,
                        limit=None, min_chars=200, excluded=None):
    """Purge excluded exports and export the remaining projects to one shared store."""
    if excluded is None:
        excluded = load_excluded_projects()
    roots, prefixes = load_local_only_paths()
    root = Path(projects_root).expanduser()
    project_dirs = sorted(p for p in root.iterdir() if p.is_dir())
    skipped = {p.name for p in project_dirs
               if is_excluded(p.name, excluded)
               or (excluded and is_excluded(p.resolve().name, excluded))}
    if excluded:
        mem_dir = Path(out_workspace).expanduser() / "memory"
        removed = _purge_excluded_docs(mem_dir, excluded | skipped)
        print(f"export_transcripts: excluded {len(skipped)} project(s); "
              f"removed {removed} stale markdown file(s)")

    written = skipped_small = skipped_empty = failed = projects = 0
    for proj_dir in project_dirs:
        if proj_dir.name in skipped:
            continue
        w, s, e, f = _export_project(proj_dir.name, proj_dir, out_workspace, limit, min_chars,
                                     roots, prefixes)
        written += w
        skipped_small += s
        skipped_empty += e
        failed += f
        projects += 1
    return written, skipped_small, skipped_empty, failed, projects


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", default="-opt-proj-Uncle-J-s-Refinery",
                    help="project dir name under ~/.claude/projects")
    ap.add_argument("--all-projects", action="store_true",
                    help="export projects outside the exclusion list into one shared store "
                         "(cross-project corpus); overrides --project")
    ap.add_argument("--out", default=str(DEFAULT_WORKSPACE),
                    help="memweave workspace dir (markdown lands in <out>/memory)")
    ap.add_argument("--limit", type=int, default=None,
                    help="export only the N most recent transcripts (per project; bounded slice)")
    ap.add_argument("--min-chars", type=int, default=200,
                    help="skip rendered docs shorter than this (trivial sessions)")
    args = ap.parse_args()

    try:
        if args.all_projects:
            written, small, empty, failed, projects = export_all_projects(
                out_workspace=args.out, limit=args.limit, min_chars=args.min_chars)
            print(f"export_transcripts: all-projects ({projects} projects) -> "
                  f"{Path(args.out).expanduser()}/memory")
        else:
            written, small, empty, failed = export_project(
                args.project, out_workspace=args.out, limit=args.limit, min_chars=args.min_chars)
            print(f"export_transcripts: project={args.project} -> {Path(args.out).expanduser()}/memory")
    except ProjectExclusionError as exc:
        print(f"export_transcripts: refusing export: {exc}", file=sys.stderr)
        return 3
    print(f"  wrote {written} markdown files; skipped {small} too-small, {empty} empty "
          f"(no conversational text); {failed} failed")
    # Non-zero on any per-file failure. The loop above deliberately keeps going so
    # one bad transcript cannot starve the corpus, but the run must still report
    # itself as unsuccessful — otherwise "resilient" degrades into "silent".
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
