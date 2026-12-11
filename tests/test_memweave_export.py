"""Unit tests for the transcript→markdown exporter pure functions
(scripts/memweave/export_transcripts.py). Stdlib-only — no model, runs anywhere.

The exporter's job is to keep the *conversation* (human prompts + assistant prose)
and drop the mechanical traffic (tool_use / tool_result / thinking) and injected
system-reminders — that noise is what tanked the old mempalace mining to ~0 recall.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "scripts" / "memweave"))

from export_transcripts import (  # noqa: E402
    DEFAULT_WORKSPACE,
    extract_text,
    iter_turns,
    render_markdown,
    strip_system_reminders,
)


def test_default_workspace_not_under_dot_memweave():
    """Regression: memweave's list_memory_files skips any path containing
    '.memweave' in its parts (its internal index dir). A workspace under a
    '.memweave'-named dir silently indexes 0 files. Keep the default clear of it."""
    assert ".memweave" not in DEFAULT_WORKSPACE.parts


def test_extract_text_from_string():
    assert extract_text("hello there") == "hello there"


def test_extract_text_joins_only_text_blocks():
    content = [
        {"type": "thinking", "thinking": "secret internal reasoning"},
        {"type": "text", "text": "first visible"},
        {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
        {"type": "text", "text": "second visible"},
    ]
    assert extract_text(content) == "first visible\n\nsecond visible"


def test_extract_text_drops_tool_result():
    content = [{"type": "tool_result", "content": "huge tool output \n with secrets"}]
    assert extract_text(content) == ""


def test_extract_text_empty_and_unknown():
    assert extract_text(None) == ""
    assert extract_text([]) == ""
    assert extract_text([{"type": "image"}]) == ""


def test_strip_system_reminders():
    raw = "real question\n<system-reminder>do X always</system-reminder>\nmore text"
    cleaned = strip_system_reminders(raw)
    assert "system-reminder" not in cleaned
    assert "do X always" not in cleaned
    assert "real question" in cleaned
    assert "more text" in cleaned


def test_strip_system_reminders_multiline():
    raw = "keep\n<system-reminder>\nline1\nline2\n</system-reminder>\nalso keep"
    cleaned = strip_system_reminders(raw)
    assert "line1" not in cleaned and "line2" not in cleaned
    assert "keep" in cleaned and "also keep" in cleaned


def _lines(*objs):
    return [json.dumps(o) for o in objs]


def test_iter_turns_keeps_user_and_assistant_text():
    lines = _lines(
        {"type": "queue-operation", "sessionId": "s"},
        {"type": "user", "message": {"role": "user", "content": "what is the plan"}},
        {"type": "assistant", "message": {"role": "assistant",
            "content": [{"type": "thinking", "thinking": "x"},
                        {"type": "text", "text": "the plan is Y"}]}},
        {"type": "user", "message": {"role": "user",
            "content": [{"type": "tool_result", "content": "noise"}]}},
        {"type": "system", "content": "system thing"},
    )
    turns = iter_turns(lines)
    assert turns == [("user", "what is the plan"), ("assistant", "the plan is Y")]


def test_iter_turns_skips_blank_and_bad_json():
    lines = ["", "   ", "{not json", json.dumps(
        {"type": "user", "message": {"role": "user", "content": "real"}})]
    assert iter_turns(lines) == [("user", "real")]


def test_iter_turns_drops_system_reminder_only_user_turn():
    lines = _lines(
        {"type": "user", "message": {"role": "user",
            "content": "<system-reminder>only a reminder</system-reminder>"}},
        {"type": "user", "message": {"role": "user", "content": "genuine ask"}},
    )
    assert iter_turns(lines) == [("user", "genuine ask")]


def test_iter_turns_drops_skill_body_injection():
    """When a skill is invoked, the harness injects the skill's full body as a
    user-role turn prefixed 'Base directory for this skill:'. That's harness
    traffic, not conversation, and stale skill copies flood prior-art search.
    Drop it like a system-reminder; keep the surrounding real turns."""
    skill_body = ("Base directory for this skill: /home/bill/.claude/skills/foo\n\n"
                  "## When to use\n\nInvoke at the start ... mempalace_search(...)")
    lines = _lines(
        {"type": "user", "message": {"role": "user", "content": "status report"}},
        {"type": "user", "message": {"role": "user", "content": skill_body}},
        {"type": "assistant", "message": {"role": "assistant",
            "content": [{"type": "text", "text": "here is the status"}]}},
    )
    assert iter_turns(lines) == [("user", "status report"),
                                 ("assistant", "here is the status")]


def test_iter_turns_keeps_user_text_mentioning_skill_mid_message():
    """Guard against over-matching: a genuine user message that merely mentions
    the phrase later in the body is real conversation and must be kept."""
    lines = _lines(
        {"type": "user", "message": {"role": "user",
            "content": "Please document the Base directory for this skill in the README."}},
    )
    assert iter_turns(lines) == [
        ("user", "Please document the Base directory for this skill in the README.")]


def test_render_markdown_structure():
    md = render_markdown("abc123", [("user", "q1"), ("assistant", "a1")],
                         project="-opt-proj-Uncle-J-s-Refinery", date_iso="2026-06-12")
    assert "# Session abc123" in md
    assert "-opt-proj-Uncle-J-s-Refinery" in md and "2026-06-12" in md
    assert "## User\n\nq1" in md
    assert "## Assistant\n\na1" in md


def test_render_markdown_empty_turns_is_empty():
    assert render_markdown("x", []) == ""


def test_export_all_projects_covers_every_project_dir(tmp_path):
    """Cross-project widening: export_all_projects must walk every project dir under
    projects_root and export each into one shared store, preserving per-file project
    metadata. Session ids are globally-unique UUIDs, so the flat memory/ dir never collides."""
    from export_transcripts import export_all_projects  # noqa: E402

    proot = tmp_path / "projects"
    specs = [("-proj-alpha", "aaaaaaaa-1111", "the alpha decision rationale "),
             ("-proj-beta", "bbbbbbbb-2222", "the beta decision rationale ")]
    for proj, sid, q in specs:
        d = proot / proj
        d.mkdir(parents=True)
        line = json.dumps({"type": "user", "message": {"role": "user", "content": q * 20}})
        (d / f"{sid}.jsonl").write_text(line + "\n")
    # a non-dir entry under the root must be skipped, not crash
    (proot / "stray-file.txt").write_text("ignore me")

    out = tmp_path / "store"
    written, small, empty, failed, projects = export_all_projects(
        projects_root=proot, out_workspace=out, min_chars=50)

    assert projects == 2
    assert written == 2
    assert failed == 0
    mem = out / "memory"
    assert (mem / "aaaaaaaa-1111.md").exists()
    assert (mem / "bbbbbbbb-2222.md").exists()
    assert "-proj-alpha" in (mem / "aaaaaaaa-1111.md").read_text()
    assert "-proj-beta" in (mem / "bbbbbbbb-2222.md").read_text()


def test_export_project_removes_stale_md_when_now_too_small(tmp_path):
    """Authoritativeness: when a tightened filter shrinks a session below min_chars,
    a re-export must DELETE the stale .md left by a prior export — otherwise the
    corpus can never shed newly-filtered content (the skill-body migration case)."""
    from export_transcripts import export_project  # noqa: E402

    proot = tmp_path / "projects"
    pdir = proot / "-proj-x"
    pdir.mkdir(parents=True)
    sid = "cccccccc-3333"
    # A session whose only real text is a tiny prompt plus a (now-filtered) skill body.
    skill_body = ("Base directory for this skill: /home/bill/.claude/skills/foo\n\n"
                  + "long skill documentation body " * 50)
    lines = [
        json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}),
        json.dumps({"type": "user", "message": {"role": "user", "content": skill_body}}),
    ]
    (pdir / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")

    out = tmp_path / "store"
    mem = out / "memory"
    mem.mkdir(parents=True)
    stale = mem / f"{sid}.md"
    stale.write_text("# Session cccccccc-3333\n\nstale pre-fix content with the skill body baked in")

    written, small, empty, failed = export_project(
        "-proj-x", projects_root=proot, out_workspace=out, min_chars=200)
    # Real text ("hi") is < 200 chars after the skill body is filtered → skipped...
    assert written == 0 and small == 1 and failed == 0
    # ...and the stale doc must be gone, not left behind.
    assert not stale.exists()


def _session(sid_dir, sid, cwds, text="the investigator saw decompiled output "):
    """Write a transcript whose turns ran in the given working directories."""
    lines = [json.dumps({"type": "user", "cwd": str(c),
                         "message": {"role": "user", "content": text * 20}})
             for c in cwds]
    (sid_dir / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")


@pytest.fixture(autouse=True)
def local_only_paths(tmp_path, monkeypatch):
    root = tmp_path / "secret-lab"
    second_root = tmp_path / "client.v2"
    file_entry = tmp_path / "x.env"
    worktrees = tmp_path / "worktrees"
    root.mkdir()
    file_entry.touch()
    worktrees.mkdir()
    policy = tmp_path / "local-only.txt"
    policy.write_text(f"# Local-only paths\n\n{root}  # existing directory\n"
                      f"{second_root}\n{file_entry}\n")
    monkeypatch.setenv("MEMWEAVE_LOCAL_ONLY_FILE", str(policy))
    monkeypatch.setenv("WORKTREES", str(worktrees))
    return policy, root, second_root, file_entry, worktrees


@pytest.fixture
def project_exports(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    projects = home / ".claude" / "projects"
    for project in ("private", "shared"):
        directory = projects / project
        directory.mkdir(parents=True)
        _session(directory, project, [tmp_path], text=f"{project} project conversation ")
    exclude_file = tmp_path / "exclude.txt"
    monkeypatch.setenv("MEMWEAVE_EXCLUDE_FILE", str(exclude_file))
    return projects, tmp_path / "store", exclude_file


def _run_export(out, *args):
    return subprocess.run(
        [sys.executable, str(_REPO / "scripts/memweave/export_transcripts.py"),
         "--out", str(out), *args],
        capture_output=True, text=True,
    )


def test_export_excludes_local_only_sessions(project_exports, local_only_paths):
    projects, out, exclude_file = project_exports
    _, root, second_root, file_entry, worktrees = local_only_paths
    exclude_file.write_text("# Allow all projects\n")
    project = projects / "shared"
    _session(project, "cwd", [project, root / "notes"])
    _session(project, "worktree-cwd", [worktrees / "secret-lab-feature"])
    _session(project, "sibling-cwd", [root.with_name("secret-labx") / "foo"])
    _session(project, "dotted", [second_root])
    _session(project, "dotted-worktree", [worktrees / "client.v2-feature"])
    _session(project, "file-entry", [file_entry])
    (project / "garbage.jsonl").write_text("broken JSON\nmore broken JSON\n")

    tool_calls = [
        ("and", "Bash", {"command": f"cd {root}&&pwd"}),
        ("semicolon", "Bash", {"command": f"cd {root}; pwd"}),
        ("pipe", "Bash", {"command": f"ls {root}|head"}),
        ("paren", "Bash", {"command": f"(cd {root})"}),
        ("dash", "Bash", {"command": f"cd {root}-other"}),
        ("dot", "Bash", {"command": f"cd {root}.v2"}),
        ("bash", "Bash", {"command": f"cd {worktrees}/secret-lab-feature"}),
        ("read", "Read", {"file_path": str(second_root / "notes.md")}),
        ("nested", "Bash", {"args": [{"command": f"cd '{second_root}'"}]}),
        ("sibling-tool", "Read", {"file_path": f"{second_root}x/foo"}),
        ("file-tool", "Read", {"file_path": str(file_entry)}),
    ]
    for session, tool, inputs in tool_calls:
        _session(project, session, [project])
        with (project / f"{session}.jsonl").open("a") as transcript:
            transcript.write(json.dumps({
                "type": "assistant",
                "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "name": tool, "input": inputs},
                ]},
            }) + "\n")

    mem = out / "memory"
    mem.mkdir(parents=True)
    for session in ("cwd", "garbage"):
        (mem / f"{session}.md").write_text("stale export")

    result = _run_export(out, "--all-projects")
    assert result.returncode == 0, result.stderr
    assert "export_transcripts: excluded 12 local-only session(s) in shared" in result.stdout
    assert {doc.stem for doc in mem.iterdir()} == {
        "private", "shared", "dash", "dot", "sibling-cwd", "sibling-tool", "file-entry", "file-tool",
    }


def test_dangling_transcript_counts_failure_and_exports_valid(project_exports):
    projects, out, exclude_file = project_exports
    exclude_file.write_text("")
    (projects / "shared" / "broken.jsonl").symlink_to("missing")

    result = _run_export(out, "--project", "shared")
    assert result.returncode == 1
    assert "1 failed" in result.stdout
    assert "broken.jsonl" in result.stderr
    assert (out / "memory/shared.md").is_file()


def test_deep_json_line_preserves_valid_turns(project_exports):
    projects, out, exclude_file = project_exports
    exclude_file.write_text("")
    with (projects / "shared/shared.jsonl").open("a") as transcript:
        transcript.write("[" * 10000 + '"cwd"\n')

    result = _run_export(out, "--project", "shared")
    assert result.returncode == 0, result.stderr
    assert "shared project conversation" in (out / "memory/shared.md").read_text()


@pytest.mark.parametrize("args", [("--all-projects",), ("--project", "shared")])
@pytest.mark.parametrize("unreadable", [False, True], ids=["missing", "unreadable"])
def test_export_refuses_without_readable_local_only_file(
    project_exports, local_only_paths, args, unreadable,
):
    _, out, exclude_file = project_exports
    policy, *_ = local_only_paths
    exclude_file.write_text("# Allow all projects\n")
    policy.unlink()
    if unreadable:
        policy.mkdir()

    result = _run_export(out, *args)
    assert result.returncode == 3
    assert "refusing export: cannot read local-only file" in result.stderr
    assert str(policy) in result.stderr
    assert not out.exists()


def test_export_all_projects_skips_listed_project(project_exports):
    from export_transcripts import export_all_projects

    projects, out, exclude_file = project_exports
    exclude_file.write_text("# Project exclusions\n\n  private  # keep out of memory\n")

    assert export_all_projects(projects_root=projects, out_workspace=out) == (1, 0, 0, 0, 1)
    assert {doc.name for doc in (out / "memory").iterdir()} == {"shared.md"}


def test_export_all_projects_removes_stale_docs_by_metadata(project_exports):
    projects, out, exclude_file = project_exports
    exclude_file.write_text("# Initially allow both projects\n")
    first = _run_export(out, "--all-projects")
    assert first.returncode == 0, first.stderr
    mem = out / "memory"
    stale = mem / "private.md"
    assert "_project: private · date: " in stale.read_text(encoding="utf-8")
    shared = (mem / "shared.md").read_bytes()
    # A transcript can disappear before its exported document does.
    (projects / "private" / "private.jsonl").unlink()
    (projects / "private").rmdir()
    exclude_file.write_text("private\n")

    result = _run_export(out, "--all-projects")
    assert result.returncode == 0, result.stderr
    assert "removed 1 stale markdown file(s)" in result.stdout
    assert not stale.exists()
    assert (mem / "shared.md").read_bytes() == shared


def test_export_project_refuses_listed_project(project_exports):
    projects, out, exclude_file = project_exports
    exclude_file.write_text("private\n")

    result = _run_export(out, "--project", "private")
    assert result.returncode == 3
    assert "project 'private' is excluded" in result.stderr
    assert not out.exists()

    from export_transcripts import ProjectExclusionError, export_project

    with pytest.raises(ProjectExclusionError, match="project 'private' is excluded"):
        export_project("private", projects_root=projects, out_workspace=out)
    assert not out.exists()


ANATOMY_LAB = "-opt-proj-anatomy-lab"


@pytest.fixture
def anatomy_lab_exports(project_exports):
    projects, out, exclude_file = project_exports
    names = (f"{ANATOMY_LAB}-inventions", f"{ANATOMY_LAB}--claude-worktrees-x",
             f"{ANATOMY_LAB}x")
    for name in names:
        directory = projects / name
        directory.mkdir()
        _session(directory, name, [projects], text=f"{name} project conversation ")
    return projects, out, exclude_file, names


def test_export_all_projects_skips_excluded_project_children(anatomy_lab_exports):
    from export_transcripts import export_all_projects

    projects, out, exclude_file, (subfolder, worktree, sibling) = anatomy_lab_exports
    exclude_file.write_text(f"{ANATOMY_LAB}\n")

    assert export_all_projects(projects_root=projects, out_workspace=out) == (3, 0, 0, 0, 3)
    mem = out / "memory"
    assert not (mem / f"{subfolder}.md").exists()
    assert not (mem / f"{worktree}.md").exists()
    assert (mem / f"{sibling}.md").is_file()


def test_export_all_projects_purges_excluded_project_children(anatomy_lab_exports):
    projects, out, exclude_file, (subfolder, worktree, sibling) = anatomy_lab_exports
    exclude_file.write_text("# Initially allow all projects\n")
    first = _run_export(out, "--all-projects")
    assert first.returncode == 0, first.stderr
    mem = out / "memory"
    # Remove the sources so the purge can only identify these docs by metadata.
    for name in (subfolder, worktree, sibling):
        assert f"_project: {name} · date: " in (mem / f"{name}.md").read_text(encoding="utf-8")
        (projects / name / f"{name}.jsonl").unlink()
        (projects / name).rmdir()
    exclude_file.write_text(f"{ANATOMY_LAB}\n")

    result = _run_export(out, "--all-projects")
    assert result.returncode == 0, result.stderr
    assert "removed 2 stale markdown file(s)" in result.stdout
    assert not (mem / f"{subfolder}.md").exists()
    assert not (mem / f"{worktree}.md").exists()
    assert (mem / f"{sibling}.md").is_file()


def test_export_project_refuses_excluded_project_child(anatomy_lab_exports):
    _, out, exclude_file, (subfolder, _, _) = anatomy_lab_exports
    exclude_file.write_text(f"{ANATOMY_LAB}\n")

    result = _run_export(out, f"--project={subfolder}")
    assert result.returncode == 3, result.stderr
    assert f"project {subfolder!r} is excluded" in result.stderr
    assert not out.exists()


def test_default_exclusions_cover_anatomy_lab_roots(monkeypatch):
    from export_transcripts import load_excluded_projects

    monkeypatch.delenv("MEMWEAVE_EXCLUDE_FILE", raising=False)
    assert {ANATOMY_LAB, "-opt-proj-worktrees-anatomy-lab"} <= load_excluded_projects()


@pytest.mark.parametrize(
    ("name", "excluded", "expected"),
    [
        (ANATOMY_LAB, {ANATOMY_LAB}, True),
        (f"{ANATOMY_LAB}-inventions", {ANATOMY_LAB}, True),
        (f"{ANATOMY_LAB}x", {ANATOMY_LAB}, False),
        (ANATOMY_LAB, set(), False),
    ],
    ids=["exact", "child", "bare-prefix", "empty"],
)
def test_is_excluded(name, excluded, expected):
    from export_transcripts import is_excluded

    assert is_excluded(name, excluded) is expected


@pytest.mark.parametrize("unreadable", [False, True], ids=["missing", "unreadable"])
def test_export_all_projects_refuses_without_readable_list(project_exports, unreadable):
    projects, out, exclude_file = project_exports
    if unreadable:
        exclude_file.mkdir()

    result = _run_export(out, "--all-projects")
    assert result.returncode == 3
    assert "cannot read project exclusion file" in result.stderr
    assert str(exclude_file) in result.stderr
    assert not out.exists()

    from export_transcripts import ProjectExclusionError, export_all_projects

    with pytest.raises(ProjectExclusionError, match="cannot read project exclusion file"):
        export_all_projects(projects_root=projects, out_workspace=out)
    assert not out.exists()


def test_export_all_projects_allows_comments_only_list(project_exports):
    from export_transcripts import export_all_projects

    projects, out, exclude_file = project_exports
    exclude_file.write_text("# No project exclusions\n\n")

    assert export_all_projects(projects_root=projects, out_workspace=out) == (2, 0, 0, 0, 2)
    assert {doc.name for doc in (out / "memory").iterdir()} == {"private.md", "shared.md"}


def test_export_skips_clean_room_investigator_sessions(tmp_path):
    """Clean-room wall: a session that ran under a directory holding the
    investigator marker must never reach the shared store, and a doc exported
    before the marker existed must be removed — otherwise an Implementer's
    memory_search could surface the Investigator's decompiled findings."""
    from export_transcripts import INVESTIGATOR_MARKER, export_project  # noqa: E402

    work = tmp_path / "work"
    investigator = work / "investigator-workspace"
    (investigator / "investigation" / "notes").mkdir(parents=True)
    (investigator / INVESTIGATOR_MARKER).write_text("")
    other = work / "other-project"
    other.mkdir()

    proot = tmp_path / "projects"
    pdir = proot / "-work"
    pdir.mkdir(parents=True)
    _session(pdir, "eeeeeeee-5555", [investigator / "investigation" / "notes"])
    _session(pdir, "ffffffff-6666", [other])

    out = tmp_path / "store"
    mem = out / "memory"
    mem.mkdir(parents=True)
    stale = mem / "eeeeeeee-5555.md"
    stale.write_text("exported before the marker was added")

    written, small, empty, failed = export_project(
        "-work", projects_root=proot, out_workspace=out, min_chars=50)

    assert written == 1 and failed == 0
    assert (mem / "ffffffff-6666.md").exists()
    assert not stale.exists()


def test_export_skips_session_that_entered_investigator_dir_midway(tmp_path):
    """A session that starts elsewhere and later works inside the investigator
    workspace carries investigator content all the same — exclude all of it."""
    from export_transcripts import INVESTIGATOR_MARKER, export_project  # noqa: E402

    investigator = tmp_path / "investigator-workspace"
    investigator.mkdir()
    (investigator / INVESTIGATOR_MARKER).write_text("")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    proot = tmp_path / "projects"
    pdir = proot / "-mixed"
    pdir.mkdir(parents=True)
    _session(pdir, "abababab-7777", [elsewhere, investigator])

    out = tmp_path / "store"
    written, small, empty, failed = export_project(
        "-mixed", projects_root=proot, out_workspace=out, min_chars=50)

    assert written == 0 and failed == 0
    assert not (out / "memory" / "abababab-7777.md").exists()


def _parse_policy_entries(path: Path) -> list[str]:
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.partition("#")[0].strip()
        if entry:
            entries.append(entry)
    return entries


def test_real_memweave_local_only_roots_non_empty():
    roots = _parse_policy_entries(_REPO / "config" / "memweave-local-only-roots.txt")
    assert len(roots) >= 1


def test_real_memweave_local_only_roots_subset_of_delegate_local_only():
    memweave_roots = _parse_policy_entries(_REPO / "config" / "memweave-local-only-roots.txt")
    delegate_entries = set(_parse_policy_entries(_REPO / "config" / "delegate-local-only.txt"))
    missing = [root for root in memweave_roots if root not in delegate_entries]
    assert not missing, f"memweave-local-only-roots.txt entries missing from delegate-local-only.txt: {missing}"


def test_export_round_trips_characters_cp1252_cannot_encode(tmp_path):
    """The regression that started this: transcripts are UTF-8, but Python picks the
    locale encoding when none is given — cp1252 on Windows. Reading UTF-8 as cp1252
    substituted U+FFFD silently, and writing it back raised UnicodeEncodeError, which
    aborted the whole run.

    Every character below is representable in UTF-8 and NOT in cp1252, so this test
    fails on Windows the moment either encoding= argument is dropped. It passes
    trivially on Linux, where the locale default is already UTF-8 — that asymmetry is
    exactly why the bug survived review, so the assertion is on content, not on the
    absence of an exception."""
    from export_transcripts import export_project  # noqa: E402

    proot = tmp_path / "projects"
    pdir = proot / "-proj-utf8"
    pdir.mkdir(parents=True)
    sid = "dddddddd-4444"
    # em dash + box drawing + CJK + emoji + the replacement char itself.
    exotic = "— ─ 日本語 🚀 café "
    line = json.dumps({"type": "user",
                       "message": {"role": "user", "content": exotic * 30}})
    (pdir / f"{sid}.jsonl").write_text(line + "\n", encoding="utf-8")

    out = tmp_path / "store"
    written, small, empty, failed = export_project(
        "-proj-utf8", projects_root=proot, out_workspace=out, min_chars=50)

    assert failed == 0, "export must not fail on characters cp1252 cannot represent"
    assert written == 1
    md = (out / "memory" / f"{sid}.md").read_text(encoding="utf-8")
    for ch in ("—", "─", "日本語", "🚀", "café"):
        assert ch in md, f"{ch!r} did not survive the export round-trip"
    assert "�" not in md, "U+FFFD in output means a lossy decode happened"
