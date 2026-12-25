"""Every jsonl feed and log the code names under state/ is rotated or exempt with a reason (QF q83).

config/state-rotation.txt covers a feed with a `jsonl <path> <limit> <keep>` rule, or exempts it with a
comment line `# exempt <path>: <reason>`. A feed matches a rule when the rule's path ends in state/<name>.
Known limit: names built from pieces at runtime (scout-callbacks, agy-denials) aren't seen by the scan.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/state-rotation.txt"
SCANNED = ["scripts", "hooks", "features", "docs/quality-framework"]
# state/NAME, and the pathlib form: "state" / "NAME"
NAMED = r"""\bstate(?:/|["']\s*/\s*["'])([A-Za-z0-9_.-]+\.%s)\b"""
FEED = re.compile(NAMED % "jsonl")
LOG = re.compile(NAMED % "log")


def code_names(pattern):
    files = [ROOT / "healthcheck.sh"]
    for top in SCANNED:
        for suffix in ("*.py", "*.sh", "*.bash"):
            files += [p for p in (ROOT / top).rglob(suffix) if "/tests/" not in str(p)]
    return {name for path in files if path.is_file()
            for name in pattern.findall(path.read_text(encoding="utf-8", errors="replace"))}


def covered():
    rotated, exempt = set(), {}
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[0] == "jsonl":
            rotated.add(fields[1].rsplit("/", 1)[-1])
        match = re.fullmatch(r"#\s*exempt\s+(\S+\.jsonl):\s*(.+)", line.strip())
        if match:
            exempt[match.group(1).rsplit("/", 1)[-1]] = match.group(2)
    return rotated, exempt


def test_every_state_jsonl_is_rotated_or_exempt():
    rotated, exempt = covered()
    missing = sorted(code_names(FEED) - rotated - set(exempt))
    assert not missing, f"add a jsonl rule or '# exempt <path>: <reason>' to {CONFIG.name}: {missing}"


def test_no_feed_is_both_rotated_and_exempt():
    rotated, exempt = covered()
    assert not rotated & set(exempt)


def test_append_only_feeds_with_no_window_reader_are_rotated():
    rotated, _ = covered()
    assert {"referee.jsonl", "local-claude.jsonl", "approval-gate-audit.jsonl", "agy-denials.jsonl"} <= rotated


def test_history_feeds_are_never_rotated():
    rotated, exempt = covered()
    for name in ("qf-audit-acks.jsonl", "self-work.jsonl", "scout-callbacks.jsonl"):
        assert name not in rotated and name in exempt


def test_every_state_log_is_rotated_or_exempt():
    text = CONFIG.read_text(encoding="utf-8")
    rules = [line.split() for line in text.splitlines()]
    ruled = {f[1].rsplit("/", 1)[-1] for f in rules if len(f) == 4 and f[0] == "file"}
    exempt = set(re.findall(r"^# exempt \S*?([^/\s]+\.log): .+", text, re.M))
    missing = sorted(code_names(LOG) - ruled - exempt)
    assert not missing, f"add a file rule or '# exempt <path>: <reason>' to {CONFIG.name}: {missing}"


def test_the_scan_sees_names_built_with_pathlib():
    assert FEED.findall('Path.home() / ".claude" / "state" / "ask-gate.jsonl"') == ["ask-gate.jsonl"]
