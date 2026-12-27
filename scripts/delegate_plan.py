#!/usr/bin/env python3
"""Pick the helper model for one piece of work, and cut its files to fit. Calls no model.

    just delegate-plan --kind code --level 2 src/a.py src/b.py
    just delegate-plan --kind review --failed heretic src/a.py     # its answer failed your check
    just delegate-plan --kind lookup --private notes.md            # must stay on this machine
    just delegate-plan --update-scores                             # after a new delegate-bench run

One piece is one story with its own check. kind and level are the bench's: 1 easy, 2 medium,
3 hard. The first model on the ladder that is allowed, measured good enough and big enough
gets the work; if none is, do it yourself (exit 3). Knobs and scores: config/delegate-cards.json.
"window" there is read live where "props" is set; for the cloud models it is a limit we
chose, not a measured one.

The bench asks one to three questions per kind and level. So a model with "min_real" or more
answers checked on real work in the last 30 days (delegate_verdict) must also have got
"min_real_accuracy" of those right. That bar is lower because real work is harder.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CARDS = ROOT / "config/delegate-cards.json"
CALLS, VERDICTS = ROOT / "state/delegate.jsonl", ROOT / "state/delegate-verdicts.jsonl"
KINDS = ("extract", "classify", "lookup", "code", "review", "reason")


def evidence(scores, kind, level):
    """(right, asked, levels) to judge by; asked is 0 when nothing covers this level.

    The weaker of this level alone and everything up to it, so easy answers can't hide failing the
    hard ones. A level that wasn't measured is judged by the harder ones."""
    by_level = {int(k): v for k, v in scores.get(kind, {}).items()}
    if level in by_level:
        sets = [{level}, {k for k in by_level if k <= level}]
    else:
        sets = [{k for k in by_level if k > level}]
    totals = [(sum(by_level[k][0] for k in ks), sum(by_level[k][1] for k in ks), sorted(ks)) for ks in sets]
    return min(totals, key=lambda t: (t[0] / t[1] if t[1] else 0, -t[1]))


def real_verdicts(calls, verdicts, since):
    """{(model, kind): [right, checked]} from the call log; the last verdict on a call counts."""
    passed = {v.get("call_id"): v.get("passed") for v in verdicts if v.get("call_id")}
    out = {}
    for c in calls:
        ok = passed.get(c.get("call_id"))
        if not isinstance(ok, bool) or not isinstance(c.get("ts"), (int, float)) or c["ts"] < since:
            continue
        model = "codex" if c.get("backend") == "codex" else c.get("model")
        tally = out.setdefault((model, c.get("task")), [0, 0])
        tally[0] += ok
        tally[1] += 1
    return out


def live_window(card):
    if card.get("props"):
        try:
            with urllib.request.urlopen(card["props"], timeout=3) as r:
                n = json.load(r)["default_generation_settings"]["n_ctx"]
            if type(n) is int and n > 0:
                return n
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return card["window"]


def local_only(paths):
    """The local-only root this work falls under, by the delegate server's own rule."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from delegate import server
    roots = server.local_only_roots()
    for p in [Path.cwd(), *paths]:
        if hit := server._under(p.resolve(), roots):
            return hit
    return None


def batches(sizes, room):
    """Files in the given order, packed into batches of at most room tokens; None if one is too big."""
    out, used = [], 0
    for path, size in sizes:
        if size > room:
            return None
        if not out or used + size > room:
            out.append([])
            used = 0
        out[-1].append(path)
        used += size
    return out or [[]]


def plan(cards, kind, level, sizes, brief=1000, private=False, web=False, failed=(), window=live_window, real=None):
    skipped, sizes = [], list(sizes)
    for card in cards["ladder"]:
        name = card["model"]
        right, asked, levels = evidence(cards["scores"].get(name, {}), kind, level)
        good, checked = (real or {}).get((name, kind), (0, 0))
        measured = f"{right} of {asked} level {'-'.join(map(str, sorted({*levels[:1], *levels[-1:]})))} questions"
        if name in failed:
            why = "already failed the check"
        elif private and not card["local"]:
            why = "work must stay on this machine"
        elif web and not card["web"]:
            why = "can't browse"
        elif not asked:
            why = f"not measured on {kind} at level {level} or harder"
        elif right / asked < cards["min_accuracy"]:
            why = f"{measured} right on {kind}"
        elif checked >= cards["min_real"] and good / checked < cards["min_real_accuracy"]:
            why = f"{good} of {checked} checked answers right on real {kind} work"
        else:
            size = window(card)
            room = int(size * cards["fill"]) - brief
            cut = batches(sizes, room) if room > 0 else None
            if cut:
                return dict(model=name, call=card["call"], measured=measured, real=[good, checked],
                            window=size, room=room, batches=cut, skipped=skipped)
            why = (f"a file is bigger than its {room}-token room; cut it at function or heading edges to use it"
                   if room > 0 else "the brief alone is too big for it")
        skipped.append(dict(model=name, why=why))
    return dict(model=None, skipped=skipped)


def update_scores():
    out = subprocess.run([sys.executable, str(ROOT / "scripts/delegate_bench.py"), "--report", "--json"],
                         capture_output=True, text=True, check=True).stdout
    cards = json.loads(CARDS.read_text())
    fresh = {}
    for r in json.loads(out):
        if r["n"]:
            fresh.setdefault(r["model"], {}).setdefault(r["kind"], {})[str(r["level"])] = [r["right"], r["n"]]
    if not fresh:
        sys.exit("no bench results on this machine; scores left alone")
    for model, kinds in fresh.items():  # a partial run replaces only what it measured
        for kind, levels in kinds.items():
            cards["scores"].setdefault(model, {}).setdefault(kind, {}).update(levels)
    head = json.dumps({k: v for k, v in cards.items() if k not in ("ladder", "scores")}, indent=2)[:-2]
    ladder = ",\n".join("    " + json.dumps(c) for c in cards["ladder"])
    scores = ",\n".join(f"    {json.dumps(m)}: {json.dumps(s)}" for m, s in sorted(cards["scores"].items()))
    CARDS.write_text(f'{head},\n  "ladder": [\n{ladder}\n  ],\n  "scores": {{\n{scores}\n  }}\n}}\n')
    print(f"scores updated for {', '.join(sorted(fresh))}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--kind", choices=KINDS)
    ap.add_argument("--level", type=int, choices=(1, 2, 3), default=2)
    ap.add_argument("--brief", type=int, default=1000, help="tokens in the brief itself (default 1000)")
    ap.add_argument("--failed", action="append", default=[], metavar="MODEL", help="repeatable")
    for name in ("private", "web", "json", "update-scores"):
        ap.add_argument("--" + name, action="store_true")
    a = ap.parse_args(argv)
    if a.update_scores:
        update_scores()
        return 0
    if not a.kind:
        ap.error("--kind is required")
    if a.brief < 0:
        ap.error("--brief can't be negative")
    if missing := [str(f) for f in a.files if not f.is_file()]:
        ap.error("not a file: " + ", ".join(missing))
    cards = json.loads(CARDS.read_text())
    if unknown := set(a.failed) - {c["model"] for c in cards["ladder"]}:
        ap.error("not on the ladder: " + ", ".join(sorted(unknown)))
    root = local_only(a.files)
    sizes = [(str(f), f.stat().st_size // cards["bytes_per_token"] + 1) for f in a.files]
    sys.path.insert(0, str(ROOT / "scripts"))
    from offload_report import read_jsonl
    real = real_verdicts(read_jsonl(CALLS), read_jsonl(VERDICTS), time.time() - 30 * 86400)
    p = plan(cards, a.kind, a.level, sizes, a.brief, a.private or bool(root), a.web, a.failed, real=real)
    p["local_only"] = str(root) if root else None
    if a.json:
        print(json.dumps(p))
        return 0 if p["model"] else 3
    for s in p["skipped"]:
        print(f"not {s['model']}: {s['why']}")
    if not p["model"]:
        print("no helper fits: do it yourself, or cut the piece smaller and ask again")
        return 3
    good, checked = p["real"]
    print(f"use {p['model']} ({p['call']}): {p['measured']} right on {a.kind}"
          + (f"; {good} of {checked} checked answers right on real work" if checked else ""))
    if a.files:
        for i, b in enumerate(p["batches"], 1):
            print(f"  piece {i} of {len(p['batches'])}: {' '.join(b)}")
    if p["call"] == "ask_heretic":
        print("  It can't open files itself: pass them as files=[absolute paths].")
    # ask_agy takes these kinds as a label only when a model is named too
    model = f"model={p['model']}, " if p["call"] == "ask_agy" else ""
    print(f"  Pass {model}task={a.kind}, and record your check with delegate_verdict: the next pick counts it.")
    print("  Check the answer yourself. If it fails, cut the piece smaller, or rerun with "
          f"--failed {p['model']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
