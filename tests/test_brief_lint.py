"""scripts/delegate/brief_lint.py: agy briefs that ask for what agy may not do are refused up front."""
import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "delegate"))
import brief_lint as bl  # noqa: E402

BRIEFS = json.loads((REPO / "tests" / "fixtures" / "agy_briefs_2026-11-01.json").read_text())
RULES = (["python", "python3", "pytest", "git status", "git log", "just", "grep"],
         ["rm", "git checkout", "git push", "curl"],
         ["/opt/proj/", "/tmp/claude-1000/"])


def kinds(problems):
    out = set()
    for p in problems:
        if "bare commands" in p:
            out.add("venv")
        elif "branch" in p:
            out.add("branch")
        elif "readable roots" in p:
            out.add("path")
        elif "denied" in p:
            out.add("denied")
        elif "no allow rule" in p:
            out.add("unlisted")
    return out


# This session's real briefs (2026-11-01): what each one broke.
@pytest.mark.parametrize("i,expected", [
    (0, {"venv"}),                      # ran .venv/bin/python (allowed by luck that run)
    (1, {"venv", "branch", "path"}),    # git checkout -b denied; ~/.code-index unreadable
    (2, {"venv", "branch", "path"}),    # same, second try
    (3, {"venv"}),                      # .venv/bin/python denied: "user denied permission"
])
def test_real_briefs_from_11_01(i, expected, monkeypatch):
    # lint() skips paths that don't exist, and these briefs name a file only William's machine has,
    # so without this the test can't pass on CI (red on main from at least 2026-11-04).
    real_exists = os.path.exists
    monkeypatch.setattr(bl.os.path, "exists",
                        lambda p: str(p).startswith("/home/bill/.code-index/") or real_exists(p))
    b = BRIEFS[i]
    assert kinds(bl.lint(b["prompt"], b["cwd"], RULES)) >= expected


def test_the_corrected_brief_passes():
    b = BRIEFS[3]
    fixed = b["prompt"].replace(".venv/bin/python -m pytest", "python3 -m pytest")
    assert bl.lint(fixed, b["cwd"], RULES) == []


def test_denied_and_unlisted_commands(tmp_path):
    p = bl.lint("Run: git push origin main\nThen run `docker ps`.", str(tmp_path), RULES)
    assert kinds(p) == {"denied", "unlisted"}


def test_env_prefix_and_chains(tmp_path):
    assert bl.lint("Run: FOO=1 pytest -q && git status", str(tmp_path), RULES) == []
    assert kinds(bl.lint("Run: pytest -q; rm -rf x", str(tmp_path), RULES)) == {"denied"}


def test_negated_instructions_are_not_requests(tmp_path):
    text = ("Do not run git. Do not create a branch. Never read /etc/hostname.\n"
            "Do not run: git checkout -b x")
    assert bl.lint(text, str(tmp_path), RULES) == []


def test_descriptive_paths_that_do_not_exist_pass(tmp_path):
    assert bl.lint("the log line says /tmp/pytest-of-x/nowhere and ~/nope/never", str(tmp_path), RULES) == []


def test_existing_path_outside_roots_is_flagged_inside_is_not(tmp_path):
    outside = "/etc/hostname"
    inside = tmp_path / "f.txt"
    inside.write_text("x")
    p = bl.lint(f"Read {outside} and {inside}", str(tmp_path), RULES)
    assert kinds(p) == {"path"} and outside in p[0]


def test_file_content_path_is_not_a_read_target(tmp_path, monkeypatch):
    real_exists = os.path.exists
    monkeypatch.setattr(bl.os.path, "exists",
                        lambda p: str(p) == "/etc/fstab" or real_exists(p))
    brief = ("Write kickstart/rhcsa.ks.in. In its %post section, add this line to /etc/fstab: "
             "`/dev/sr0 /mnt/dvd iso9660 ro,nofail 0 0`.")
    problems = bl.lint(brief, str(tmp_path), RULES)
    assert not any("/etc/fstab" in problem for problem in problems), problems


def test_file_content_command_is_not_a_run_request(tmp_path):
    brief = ("Write kickstart/rhcsa.ks.in. Its %post section must run "
             "`subscription-manager config --rhsm.manage_repos=0`.")
    problems = bl.lint(brief, str(tmp_path), RULES)
    assert not any("subscription-manager" in problem for problem in problems), problems


def test_bare_top_level_dirs_are_description(tmp_path):
    # brief 3 (11-01): "Build a FAKE /proc and socket dir under tmp_path"
    assert bl.lint("Build a FAKE /proc and a fake /run under tmp_path", str(tmp_path), RULES) == []


def test_urls_are_not_paths(tmp_path):
    assert bl.lint("See https://example.com/docs/x and http://10.0.0.100:3000/bill", str(tmp_path), RULES) == []


def test_branch_phrasings(tmp_path):
    for t in ("Work on a new git branch `feat/x`.", "Create a branch for it.", "git checkout -b feat/x"):
        assert kinds(bl.lint(t, str(tmp_path), RULES)) == {"branch"}, t


def test_real_permissions_file_parses():
    rules = bl.load_rules()
    assert rules is not None
    allow, deny, roots = rules
    assert "python3" in allow and "git checkout" in deny and "/opt/proj/" in roots


def test_missing_permissions_skips_command_rule_only(tmp_path):
    assert bl.load_rules(tmp_path / "missing.json") is None


def test_run_agy_refuses_before_calling_agy(monkeypatch, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("delegate_server_lint", REPO / "scripts/delegate/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)  # several test files import a module named "server"
    monkeypatch.setattr(server, "LOG_PATH", None)
    called = []
    out = server.run_agy("Create a new branch and run: .venv/bin/python -m pytest", cwd=str(tmp_path),
                         ask=lambda *a, **k: called.append(1) or {"ok": True})
    assert out["error"] == "brief_lint" and not called and out["problems"]


# --- agy friction review 11-06, item D: briefs copied into the output ---

def test_echoed_runs_catches_the_msa_line():
    brief = ('Check the indemnity clause. Search for the phrase "and do NOT make the client '
             'indemnify the contractor for its own negligence" to confirm.')
    draft = ("7. Indemnity. Each party indemnifies the other, and do NOT make the client "
             "indemnify the contractor for its own negligence.")
    runs = bl.echoed_runs(brief, draft)
    assert runs == ["and do not make the client indemnify the contractor for its own negligence"]


def test_echoed_runs_ignores_short_shared_phrases():
    assert bl.echoed_runs("write a short note about the weekly backup job", "the weekly backup job ran") == []


def test_read_only_hashers_are_allowed_by_the_real_rules(tmp_path):
    # mtw2 11-22: `sha256sum lua/parley_bridge.lua` was auto-denied and the denial ended a 10-min job
    rules = bl.load_rules(Path(os.environ.get("BRIEF_LINT_PERMISSIONS") or bl.PERMISSIONS))
    assert rules is not None
    for cmd in ("sha256sum", "sha1sum", "md5sum", "cksum"):
        problems = bl.lint(f"Run: {cmd} notes.txt", str(tmp_path), rules)
        assert "unlisted" not in kinds(problems), (cmd, problems)


def test_paths_in_a_content_fence_are_text_not_read_requests(tmp_path, monkeypatch):
    # rhcsa-lab flashcards (incident audit, 2026-12-06): literal question text naming host paths was refused.
    host_paths = {"/etc/modprobe.d", "/proc/cmdline"}
    monkeypatch.setattr(bl.os.path, "exists", lambda path: str(path) in host_paths)
    rules = ([], [], [str(tmp_path) + "/"])
    for label in ("content", "text", "md", "markdown", "plain", "txt"):
        brief = ("Write flashcards.md with these literal question texts.\n"
                 f"```{label}\nWhat belongs in /etc/modprobe.d?\nWhat does /proc/cmdline show?\n```")
        assert bl.lint(brief, str(tmp_path), rules) == [], label


def test_a_read_in_a_shell_or_unlabelled_fence_or_prose_is_still_flagged(tmp_path, monkeypatch):
    monkeypatch.setattr(bl.os.path, "exists", lambda path: str(path) == "/etc/modprobe.d")
    rules = ([], [], [str(tmp_path) + "/"])
    for brief in ("```bash\ncat /etc/modprobe.d\n```", "```\ncat /etc/modprobe.d\n```",
                  "Read /etc/modprobe.d and summarise it.",
                  "```content\nquestion text\n```\nThen read /etc/modprobe.d."):
        problems = bl.lint(brief, str(tmp_path), rules)
        assert problems and "/etc/modprobe.d" in problems[0], brief


# q64 (12-06): review briefs ask numbered QUESTIONS about commands; those name a command, they don't
# ask agy to run it. A numbered or lettered STEP that says "Run ..." is still a request.
@pytest.mark.parametrize("brief", [
    "Review the diff.\n(2) If a script does run `git push origin x`, is the hook skipped?\n",
    "Questions:\n1. Does the gate still fire when you run `curl -X POST x` in a chain?\n",
    "A. What happens if someone would run: rm -rf build?\n",
    "(b) Is it safe that the installer may run `git checkout main`?\n",
])
def test_numbered_questions_about_commands_are_not_run_requests(brief, tmp_path):
    assert bl.run_requests(brief) == []
    assert bl.lint(brief, str(tmp_path), RULES) == []


@pytest.mark.parametrize("brief", [
    "1. Run `curl -X POST x`.\n2. Report the output.\n",
    "(2) Run: rm -rf build\n",
    "A. run `git push origin x` and say what it prints\n",
    "Run `curl x` and tell me: does it work?\n",
    # manager review r1: a polite request phrased as a question is still a request
    "Can you run `curl x` and tell me if it passes?\n",
    "Could you please run `rm -rf build`?\n",
    "Please run `git push origin x`?\n",
    "Would you execute this: run `curl -X POST x`?\n",
    "I'd like you to run `git checkout main`, ok?\n",
    "2. Go ahead and run `rm -rf build`?\n",
])
def test_numbered_run_steps_are_still_requests(brief, tmp_path):
    assert bl.run_requests(brief)
    assert any("denied" in p for p in bl.lint(brief, str(tmp_path), RULES))


# 2026-12-25: 1,171 real briefs replayed; most refusals were for text that asked agy for nothing.
@pytest.mark.parametrize("brief", [
    "The check I will run: every path in the file must exist.\n",
    "My check on your work: I'll run `.venv/bin/pytest -q` in this worktree myself.\n",
    "How I'll check: run `.venv/bin/python -m pytest -q tests/x.py`.\n",
    "The gate printed `first run: changed=2` and \"second run: changed=0\".\n",
    "Two rules from the last run:\n- Write files only inside this repo.\n",
    "agy can't run `uvx`.\n",
    "FACTS from a captured run (agy asked to run `touch /tmp/x`).\n",
    "Write this file.\n```content\nRun: rm -rf build\nCreate a new branch.\n```\n",
    'Run: grep -rnE "vault|obsidian|mirror" docs\n',
    "Run: `git log main...x` (PR 5: the guard; it fails closed).\n",
])
def test_text_that_asks_agy_for_nothing_passes(brief, tmp_path):
    assert bl.lint(brief, str(tmp_path), RULES) == []


@pytest.mark.parametrize("brief", [
    "You must run `docker ps`.\n",
    "agy should run `docker ps`.\n",
    "Also run `docker ps`.\n",
    "Now re-run `docker ps`.\n",
    "When done, run: docker ps\n",
    "Run: git log | docker ps\n",
    "Run: `docker ps` (it lists them)\n",
    "I will read the diff. Run `docker ps`.\n",
])
def test_real_run_requests_are_still_flagged(brief, tmp_path):
    assert kinds(bl.lint(brief, str(tmp_path), RULES)) == {"unlisted"}


@pytest.mark.parametrize("brief,flagged", [
    ("Read a.md and the note /etc/hostname.", True),
    ("The review is now at /etc/hostname (your scratch dir).", True),
    ("Read these first:\n- a.md\n- the old log /etc/hostname\n", True),
    ("Inputs:\n- a.png\n- Screenshots: /etc/hostname\n", True),
    ("Do not read a.md, b.md or anything else that is kept under /etc/hostname.", False),
    ("Start the script with #!/etc/hostname and read nothing else.", False),
    ("Read a.md. The unit appends to /etc/hostname.", False),
    ("The jail mounts /etc/hostname only for codex jobs.", False),
    ("Read a.md with `2>/dev/null` and /dev/tty.", False),
])
def test_a_path_is_flagged_only_when_the_brief_asks_to_read_it(brief, flagged, tmp_path, monkeypatch):
    monkeypatch.setattr(bl.os.path, "exists", lambda p: True)
    rules = ([], [], [str(tmp_path) + "/"])
    assert (kinds(bl.lint(brief, str(tmp_path), rules)) == {"path"}) is flagged


def test_a_file_in_tmp_is_refused_because_the_sandbox_has_its_own_tmp(tmp_path, monkeypatch):
    # 12-31: the lint called /tmp/claude-1000 readable, agy's sandbox showed an empty /tmp, and the review read nothing.
    monkeypatch.setattr(bl.os.path, "exists", lambda p: True)
    problems = bl.lint("Read /tmp/claude-1000/qfr/swap.sh and review it.", "/opt/proj/x", RULES)
    assert kinds(problems) == {"path"}
    assert "/tmp/claude-1000," not in problems[0] and "/tmp/claude-1000)" not in problems[0]


def test_the_jobs_scratch_folder_is_readable_and_named_in_a_refusal(tmp_path):
    scratch = tmp_path / "agy-scratch" / "job-1"
    other = tmp_path / "agy-scratch" / "job-2"
    for folder in (scratch, other):
        folder.mkdir(parents=True)
        (folder / "swap.sh").write_text("true\n")
    assert bl.lint(f"Read {scratch}/swap.sh and review it.", "/opt/proj/x", RULES, scratch=str(scratch)) == []
    problems = bl.lint(f"Read {other}/swap.sh and review it.", "/opt/proj/x", RULES, scratch=str(scratch))
    assert kinds(problems) == {"path"} and f"copy the file to {scratch}" in problems[0]
