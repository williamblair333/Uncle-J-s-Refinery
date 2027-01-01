"""Every hook script is named in the evidence of STANDARDS.md's behaviour-bench-per-hook row.

A new hook fails here until someone has measured it on real transcripts and written down what came out.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Not hooks that steer a session: shared helpers and the scripts a person or another hook calls.
HELPERS = {"check_clears.py", "write-clearance-token.sh"}


def evidence(text):
    start = text.index("- id: behaviour-bench-per-hook")
    return text[start:text.index("\n  - id: ", start)]


def unnamed(text, paths):
    row = evidence(text)

    def known(p):
        # a feature's session-start.sh goes by the feature's name
        name = p.parts[1] if p.stem == "session-start" else p.stem
        return name in row or name.replace("_", "-") in row

    return sorted(p.as_posix() for p in paths if p.name not in HELPERS and not known(p))


def scripts():
    return [p.relative_to(ROOT) for pattern in ("hooks/discipline/*", "hooks/guardrails/*", "hooks/pre-mortem-guard/*",
                                                "features/*/hooks/*")
            for p in ROOT.glob(pattern) if p.suffix in (".sh", ".py")]


def test_every_hook_script_has_evidence():
    found = scripts()
    assert len(found) > 30
    missing = unnamed((ROOT / "STANDARDS.md").read_text(encoding="utf-8"), found)
    assert not missing, f"no evidence in STANDARDS.md, behaviour-bench-per-hook: {missing}"


def test_a_new_hook_is_caught():
    text = "  - id: behaviour-bench-per-hook\n    evidence: old-guard, tool-recipes\n  - id: next\n    evidence: new-guard\n"
    paths = [Path("hooks/discipline/old_guard.py"), Path("features/tool-recipes/hooks/session-start.sh"),
             Path("hooks/discipline/new-guard.sh")]
    assert unnamed(text, paths) == ["hooks/discipline/new-guard.sh"]
