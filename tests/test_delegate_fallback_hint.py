from pathlib import Path


def test_exhausted_tier_hint_mentions_ask_codex():
    server = Path(__file__).resolve().parents[1] / "scripts" / "delegate" / "server.py"
    lines = server.read_text(encoding="utf-8").splitlines()
    hint = next(
        (line for previous, line in zip(lines, lines[1:])
         if "all models in tier {tier} exhausted" in previous and '"hint":' in line),
        "",
    )
    assert "ask_codex" in hint
