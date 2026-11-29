#!/usr/bin/env python3
"""Patch the upstream langfuse_hook.py in place (run by install-langfuse.sh, safe to re-run).

  python3 scripts/patch_langfuse_hook.py ~/.claude/hooks/langfuse_hook.py

1-2. AGENT_ROLE tagging for multi-agent runs (--decompose mode), in tags and trace metadata.
3-4. Memory: upstream reads every changed transcript whole, twice per run: once just for its
     first line, once for the lines after last_line. A 145 MB transcript took the hook from
     59 MB to 1,361 MB (measured 2026-11-29), in every session's Stop hook for ~10 s. That
     pushed free RAM under comfy_job's 4 GiB floor mid-render. Patch 3 reads only line 1;
     patch 4 streams the file and keeps only the new lines, numbered exactly as
     `text.strip().split("\\n")` numbered them, so the saved last_line stays valid.

The file is replaced atomically (other sessions run the hook while this writes). Exits 1 if a
memory patch's anchor is missing and the patch isn't already there: an upstream change would
otherwise bring the 1.4 GB read back silently.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

HELPERS_MARK = "# --- uncle-j: streaming transcript reads ---"
HELPERS = HELPERS_MARK + '''


def _first_line(path) -> str:
    """Line 1 of a file (no newline, a \\r kept), without reading the rest of it."""
    with open(path) as f:
        return f.readline().rstrip("\\n")


class _TailLines:
    """The lines of a file numbered as text.strip().split("\\n") numbers them, keeping only
    those from index `start` on. len() is the full count; [i] works for i >= start."""

    def __init__(self, path, start: int):
        self._tail = {}
        self._n = 0
        self._last = None          # index of the last line holding non-whitespace
        pending = []               # whitespace-only lines after the last content line
        with open(path) as f:
            for raw in f:
                line = raw[:-1] if raw.endswith("\\n") else raw
                if not line.strip():
                    if self._last is not None:
                        pending.append(line)
                    continue       # leading blank lines vanish under strip()
                for blank in pending:
                    self._keep(blank, start)
                pending = []
                if self._last is None:
                    line = line.lstrip()
                self._last = self._n
                self._keep(line, start)
        if self._last is None:     # "".split("\\n") == [""]
            self._n = 0
            self._keep("", start)
        elif self._last in self._tail:
            self._tail[self._last] = self._tail[self._last].rstrip()

    def _keep(self, line: str, start: int) -> None:
        if self._n >= start:
            self._tail[self._n] = line
        self._n += 1

    def __len__(self) -> int:
        return self._n

    def __getitem__(self, i: int) -> str:
        return self._tail[i]

'''

FIRST_LINE = re.compile(r'(\w+)\.read_text\(\)\.split\("\\n"\)\[0\]')
FULL_READ = 'transcript_file.read_text().strip().split("\\n")'
FULL_READ_NEW = '_TailLines(transcript_file, last_line)'
IMPORT_ANCHOR = "\nimport socket\n"


def patch_agent_role(content: str) -> str:
    old1 = '    tags = ["claude-code"]\n    if project_name:\n        tags.append(project_name)'
    new1 = ('    tags = ["claude-code"]\n    if project_name:\n        tags.append(project_name)\n'
            '    agent_role = os.environ.get("AGENT_ROLE", "")\n'
            '    if agent_role:\n        tags.append(f"role:{agent_role}")')
    if old1 in content and 'AGENT_ROLE' not in content:
        content = content.replace(old1, new1, 1)
        print('  OK  AGENT_ROLE patch 1 (tags) applied')
    else:
        print('  OK  AGENT_ROLE patch 1 (tags) already present or anchor not found (no-op)')

    pat2 = (r'langfuse\.update_current_trace\(\s*\n\s*session_id=session_id,\s*\n\s*tags=tags,\s*\n'
            r'\s*metadata=\{\s*\n[^}]+\},\s*\n\s*\)')
    new2 = ('trace_metadata = {\n'
            '            "source": "claude-code",\n'
            '            "turn_number": turn_num,\n'
            '            "session_id": session_id,\n'
            '            "project": project_name,\n'
            '        }\n'
            '        if agent_role:\n'
            '            trace_metadata["agent_role"] = agent_role\n'
            '        langfuse.update_current_trace(\n'
            '            session_id=session_id,\n'
            '            tags=tags,\n'
            '            metadata=trace_metadata,\n'
            '        )')
    if 'trace_metadata' not in content:
        new_content = re.sub(pat2, new2, content, count=1, flags=re.DOTALL)
        if new_content != content:
            content = new_content
            print('  OK  AGENT_ROLE patch 2 (metadata) applied')
        else:
            print('  WARN  AGENT_ROLE patch 2 (metadata): anchor not matched in template '
                  '(check hook layout)')
    else:
        print('  OK  AGENT_ROLE patch 2 (metadata) already present (no-op)')
    return content


def patch_memory(content: str) -> tuple[str, list[str]]:
    """(content, problems). Problems name a memory patch whose anchor is gone."""
    problems = []
    if HELPERS_MARK not in content:
        if IMPORT_ANCHOR not in content:
            problems.append("helpers: anchor 'import socket' not found")
            return content, problems
        content = content.replace(IMPORT_ANCHOR, IMPORT_ANCHOR + "\n\n" + HELPERS, 1)
        print('  OK  memory helpers added')

    content, n3 = FIRST_LINE.subn(r'_first_line(\1)', content)
    if n3:
        print(f'  OK  memory patch 3 (first line only) applied at {n3} place(s)')
    elif content.count('_first_line(') < 2:   # the def alone: no call site was ever patched
        problems.append('patch 3: no read_text().split("\\n")[0] to replace')
    else:
        print('  OK  memory patch 3 already present (no-op)')

    n4 = content.count(FULL_READ)
    if n4:
        content = content.replace(FULL_READ, FULL_READ_NEW)
        print(f'  OK  memory patch 4 (stream new lines) applied at {n4} place(s)')
    elif FULL_READ_NEW not in content:
        problems.append('patch 4: no transcript_file.read_text().strip().split("\\n") to replace')
    else:
        print('  OK  memory patch 4 already present (no-op)')
    return content, problems


def write_atomic(path: Path, content: str) -> None:
    mode = path.stat().st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 2
    path = Path(argv[0]).expanduser()
    original = path.read_text()
    content = patch_agent_role(original)
    content, problems = patch_memory(content)
    if problems:
        for p in problems:
            print(f'  WARN  memory {p}: upstream changed, the hook may read whole transcripts again',
                  file=sys.stderr)
        return 1
    compile(content, str(path), "exec")   # never install a file that doesn't parse
    if content != original:
        write_atomic(path, content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
