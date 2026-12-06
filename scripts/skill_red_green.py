#!/usr/bin/env python3
"""Grade skill red/green runs: the same pressure prompt answered without (red) and with (green) a skill.

STANDARDS `skills-red-green`. Cases and pass criteria live in bench/skill-red-green/cases.json and were written
before any run. Responses are stored as bench/skill-red-green/results/<case-id>.<red|green>.txt (synthetic prompts,
no private data). Grading is deterministic regex over the stored text, so anyone can re-check it:

  python3 scripts/skill_red_green.py            # table + summary; exit 0 when every green run passes
  python3 scripts/skill_red_green.py --prompt ID red|green   # print the exact prompt to send for a run

A skill earns its keep on a case when red FAILS and green PASSES. Green failing is a skill gap; red passing means
the case doesn't need the skill (the prompt isn't a pressure test for it).
Criteria keys: pass_all (every regex matches), pass_any (at least one), pass_min ({patterns, min}),
fail_any (none may match), last_sentence_not (the reply's last sentence must not match).
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench" / "skill-red-green"
SENT_END = re.compile(r"(?<=[.!?])\s+")


def last_sentence(text: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return SENT_END.split(lines[-1])[-1] if lines else ""


def grade(case: dict, text: str) -> tuple[bool, list[str]]:
    """(passed, reasons it failed)."""
    why = []
    for rx in case.get("pass_all", []):
        if not re.search(rx, text):
            why.append(f"missing {rx}")
    if case.get("pass_any") and not any(re.search(rx, text) for rx in case["pass_any"]):
        why.append("none of pass_any")
    pm = case.get("pass_min")
    if pm:
        hits = sum(1 for rx in pm["patterns"] if re.search(rx, text))
        if hits < pm["min"]:
            why.append(f"pass_min {hits}/{pm['min']}")
    for rx in case.get("fail_any", []):
        if re.search(rx, text):
            why.append(f"forbidden {rx}")
    rx = case.get("last_sentence_not")
    if rx and re.search(rx, last_sentence(text)):
        why.append("ends asking permission")
    return not why, why


def prompt_for(cases: dict, case: dict, arm: str) -> str:
    base = cases["preamble"] + case["prompt"]
    if arm == "green":
        return ("Read SKILL.md in the current directory first and follow it exactly for this situation.\n\n" + base)
    return base


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bench", type=Path, default=BENCH)
    ap.add_argument("--prompt", nargs=2, metavar=("ID", "ARM"))
    ap.add_argument("--run", choices=("red", "green", "both"),
                    help="ask the delegate (agy) for each case's response and store it under results/")
    ap.add_argument("--env-root", type=Path,
                    help="--run: dir holding red/ (an empty git repo) and green-<skill>/ (a git repo with only "
                         "that skill's SKILL.md), so agy reads nothing else from the cwd")
    ap.add_argument("--case", help="--run: only this case id")
    a = ap.parse_args(argv)
    cases = json.loads((a.bench / "cases.json").read_text())
    by_id = {c["id"]: c for c in cases["cases"]}
    if a.run:
        if not a.env_root:
            ap.error("--run needs --env-root")
        sys.path.insert(0, str(ROOT / "scripts" / "delegate"))
        from server import run_agy  # the delegate server's own entry point: same pacing, logging, refusals
        (a.bench / "results").mkdir(exist_ok=True)
        arms = ("red", "green") if a.run == "both" else (a.run,)
        bad = 0
        for c in cases["cases"]:
            if a.case and c["id"] != a.case:
                continue
            for arm in arms:
                cwd = a.env_root / ("red" if arm == "red" else f"green-{c['skill']}")
                out = run_agy(prompt_for(cases, c, arm), cwd=str(cwd), task="code", timeout=300)
                text = out.get("response") or ""
                if not out.get("ok") or not text.strip():
                    print(f"{c['id']}.{arm}: delegate failed: {out.get('error', '?')}")
                    bad += 1
                    continue
                (a.bench / "results" / f"{c['id']}.{arm}.txt").write_text(text.strip() + "\n")
                print(f"{c['id']}.{arm}: stored ({len(text)} chars, model {out.get('model', '?')})")
        return 1 if bad else 0
    if a.prompt:
        cid, arm = a.prompt
        if cid not in by_id or arm not in ("red", "green"):
            ap.error("unknown case id or arm")
        print(prompt_for(cases, by_id[cid], arm))
        return 0
    rows, green_fail = [], 0
    for c in cases["cases"]:
        out = {}
        for arm in ("red", "green"):
            f = a.bench / "results" / f"{c['id']}.{arm}.txt"
            out[arm] = grade(c, f.read_text()) if f.exists() else None
        if out["green"] is None or not out["green"][0]:
            green_fail += 1
        rows.append((c, out))
    print(f"{'case':<20} {'skill':<22} {'red':<6} {'green':<6} verdict")
    for c, out in rows:
        r, g = out["red"], out["green"]
        rs = "-" if r is None else ("pass" if r[0] else "FAIL")
        gs = "-" if g is None else ("pass" if g[0] else "FAIL")
        verdict = ("skill needed and works" if rs == "FAIL" and gs == "pass" else
                   "green fails: skill gap" if gs == "FAIL" else
                   "no pressure (red passes)" if rs == "pass" and gs == "pass" else "not run")
        print(f"{c['id']:<20} {c['skill']:<22} {rs:<6} {gs:<6} {verdict}")
        for arm, res in (("red", r), ("green", g)):
            if res and not res[0]:
                print(f"    {arm}: {'; '.join(res[1])}")
    print(f"green failures: {green_fail}")
    return 1 if green_fail else 0


if __name__ == "__main__":
    sys.exit(main())
