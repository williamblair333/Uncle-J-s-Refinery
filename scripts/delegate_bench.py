#!/usr/bin/env python3
"""Measure delegate accuracy by kind and difficulty.

    just delegate-bench --list
    just delegate-bench --model heretic --model codex --kind review --repeat 2
    just delegate-bench --case crates --model ask_local --redo
    just delegate-bench --report --json
    just delegate-bench --selftest

Append attempts to state/delegate-bench/results.jsonl. Reports include all
attempts for current case hashes. Median seconds covers all backend calls.

Read the result with care: four cases per kind is a small sample. 4/4 doesn't prove a
model reliable; 0/4 or 1/4 is a good reason not to send it that kind of work. no_reply
is about availability, never about ability. format counts right answers wrapped in text
the prompt told the model to leave out: right, but a script must unwrap them. Use --repeat to see how steady an answer is.
Run the two local models in separate commands: both loaded at once can fill the RAM.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import random
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "bench/delegate-cases.json"
RESULTS = ROOT / "state/delegate-bench/results.jsonl"
# agy reports this when a side tool call was refused, although the full answer came back.
TOOL_FAILED = "a tool call failed"


def lookup(seed, lines, question):
    rng = random.Random(seed)
    records = [(i, rng.choice("ABCD"), rng.choice(["in", "out"]), rng.randrange(10, 100))
               for i in range(1, lines + 1)]
    ledger = "\n".join(f"entry {i} | bay {b} | {op} | units {u}" for i, b, op, u in records)
    if question == "single":
        i, _, _, answer = records[lines * 2 // 3]
        query = f"How many units are listed at entry {i}?"
    elif question == "difference":
        query = "Subtract the units at entry 83 from those at entry 453, ignoring direction."
        answer = records[452][3] - records[82][3]
    elif question == "count":
        query = "Count outbound entries for bay C with at least 70 units."
        answer = sum(b == "C" and op == "out" and u >= 70 for _, b, op, u in records)
    elif question == "net":
        query = "For bays B and D together, sum inbound units minus outbound units, even entry numbers only."
        answer = sum(u if op == "in" else -u for i, b, op, u in records
                     if i % 2 == 0 and b in "BD")
    else:
        raise ValueError(question)
    return ledger + "\n" + query, answer


def load_cases():
    cases = json.loads(CASES.read_text())
    for c in cases:
        if "generate" in c:
            text, value = lookup(**c["generate"])
            c["prompt"] = text + "\n" + c["prompt"]
            c["check"]["expected"] = str(value)
            c.update(good=f"ANSWER: {value}", bad=f"ANSWER: {value + 1}")
        c["hash"] = hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest()
    return cases


def unfence(reply, language):
    text = reply.strip()
    match = re.fullmatch(r"\x60{3}(?:" + language + r")?\s*\n(.*?)\n?\x60{3}", text, re.S | re.I)
    return match[1] if match else text


def check_python(reply, asserts):
    if not shutil.which("bwrap"):
        return "no_reply", "no sandbox"
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    for directory in ("/usr", "/lib", "/lib64"):
        if Path(directory).exists():
            cmd.extend(["--ro-bind", directory, directory])
    cmd += ["--tmpfs", "/tmp", "--chdir", "/tmp", "/usr/bin/python3", "-I", "-S", "-"]
    token = secrets.token_hex(32)
    code = unfence(reply, "python|py")
    wrapper = f"""import resource
resource.setrlimit(resource.RLIMIT_AS, (268435456, 268435456))
resource.setrlimit(resource.RLIMIT_FSIZE, (1048576, 1048576))
scope = {{}}
exec({code!r}, scope)
exec({chr(10).join(asserts)!r}, scope)
print({token!r})
"""
    try:
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            proc = subprocess.run(cmd, input=wrapper.encode(), stdout=output, stderr=errors,
                                  timeout=10, env={})
            errors.seek(0)
            if errors.read(256).startswith(b"bwrap:"):
                return "no_reply", "no sandbox"
            output.seek(0)
            ok = proc.returncode == 0 and output.read().rstrip().endswith(token.encode())
    except OSError:
        return "no_reply", "no sandbox"
    except subprocess.TimeoutExpired:
        return "fail", "code timed out"
    return ("pass" if ok else "fail"), ""


def matches(check, reply):
    if check["type"] == "answer":
        last = reply.strip().splitlines()[-1] if reply.strip() else ""
        last = last.replace("*", "").replace("`", "").lstrip("#").strip()  # bold or a heading is still right
        return last in {"ANSWER: " + x for x in [check["expected"], *check.get("accepted", [])]}
    try:
        data = json.loads(unfence(reply, "json"))
    except (ValueError, RecursionError):
        return False
    if check["type"] == "json":
        return json.dumps(data, sort_keys=True) == json.dumps(check["expected"], sort_keys=True)
    if not isinstance(data, dict) or set(data) != {"lines"}:
        return False
    lines = data["lines"]
    if not isinstance(lines, list) or any(type(i) is not int for i in lines):
        return False
    groups = check["bugs"]
    if not groups:
        return not lines
    hits = set(lines)
    return all(hits.intersection(g) for g in groups) and len(hits.difference(*groups)) <= 1


def score(case, reply):
    check = case["check"]
    if check["type"] == "python":
        outcome, error = check_python(reply, check["asserts"])
        blocks = re.findall(r"\x60{3}(?:python|py)?\s*\n(.*?)\x60{3}", reply, re.S | re.I)
        if outcome == "fail" and blocks and len(unfence(reply, "python|py")) == len(reply.strip()):
            # Prose around the code: the longest fenced block is the function it was asked for.
            if check_python(max(blocks, key=len), check["asserts"])[0] == "pass":
                return "format", ""
        return outcome, error
    if matches(check, reply):
        return "pass", ""
    if check["type"] != "answer":
        # The last fenced block: right content inside prose the prompt told the model to leave out.
        blocks = re.findall(r"\x60{3}(?:json)?\s*\n(.*?)\x60{3}", reply, re.S | re.I)
        # Or the last line, when the answer stands there bare after an explanation.
        if any(matches(check, text) for text in blocks[-1:] + reply.strip().splitlines()[-1:]):
            return "format", ""
    return "fail", ""


def ask(model, prompt):
    if __package__:
        from scripts.delegate import server
    else:
        from delegate import server
    if model == "heretic":
        return server.run_heretic(prompt)
    if model == "ask_local":
        return server.run_ask_local(prompt)
    with tempfile.TemporaryDirectory() as cwd:
        subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
        if model == "codex":
            return server.run_codex(prompt, cwd=cwd)
        return server.run_agy(prompt, cwd=cwd, model=model, task=None)


def attempt(model, case):
    start = time.monotonic()
    try:
        result = ask(model, case["prompt"])
    except Exception as exc:
        result = {"ok": False, "error": str(exc) or type(exc).__name__}
    seconds = round(time.monotonic() - start, 3)
    reply = next((result[k] for k in ("response", "text", "answer", "reply")
                  if isinstance(result.get(k), str)), "")
    error = str(result.get("error") or "")
    answered = reply.strip() and error.startswith(TOOL_FAILED)
    if (error or not result.get("ok", True)) and not answered:
        outcome, error = "no_reply", error or "backend error"
    else:
        outcome, note = score(case, reply)
        error = note or error
    return dict(model=model, id=case["id"], case_hash=case["hash"], kind=case["kind"],
                level=case["level"], outcome=outcome, error=error, seconds=seconds,
                reply=reply, timestamp=time.time(), retry_after=result.get("retry_after"))


def run(models, cases, rows, repeat, redo):
    done = Counter((r["model"], r["id"]) for r in rows if r["outcome"] != "no_reply")
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS.open("a") as stream:
        for model in models:
            streak = 0
            for case in cases:
                needed = repeat if redo else repeat - done[model, case["id"]]
                for _ in range(needed):
                    row = attempt(model, case)
                    print(json.dumps(row), file=stream, flush=True)
                    rows.append(row)
                    print(model, case["id"], row["outcome"], row["error"], file=sys.stderr)
                    streak = streak + 1 if row["outcome"] == "no_reply" else 0
                    if row["error"] == "agy_paced":
                        print(f"{model} stopped. Wait {row['retry_after'] or 0}s and rerun "
                              "without --redo to resume.", file=sys.stderr)
                        break
                    if streak == 2:
                        print(f"{model} stopped after two consecutive no_reply results", file=sys.stderr)
                        break
                else:
                    continue
                break


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["model"], r["kind"], r["level"]].append(r)
    for (model, kind, level), group in sorted(groups.items()):
        counts = Counter(r["outcome"] for r in group)
        right = counts["pass"] + counts["format"]
        n = right + counts["fail"]
        yield dict(model=model, kind=kind, level=level, right=right, n=n,
                   accuracy=right / n if n else None, format=counts["format"],
                   no_reply=counts["no_reply"],
                   median_seconds=statistics.median(
                       [r["seconds"] for r in group if r["outcome"] != "no_reply"] or [0.0]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("model", "kind", "case"):
        ap.add_argument("--" + name, action="append")
    for name in ("list", "redo", "report", "json", "selftest"):
        ap.add_argument("--" + name, action="store_true")
    ap.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args(argv)
    cases = [c for c in load_cases() if (not a.kind or c["kind"] in a.kind)
             and (not a.case or c["id"] in a.case)]
    if not cases or a.repeat < 1:
        ap.error("select at least one case and a positive repeat count")
    if a.list:
        items = [{k: c[k] for k in ("id", "kind", "level")} for c in cases]
        print(json.dumps(items) if a.json else "\n".join(
            "{kind:<10} {level} {id}".format(**c) for c in items))
        return 0
    if a.selftest:
        failures = []
        for case in cases:
            for key, expected in (("good", "pass"), ("bad", "fail")):
                outcome, error = score(case, case[key])
                if outcome != expected:
                    failures.append(f"{case['id']} {key}: {outcome} {error}")
        print(json.dumps(failures) if a.json else "\n".join(failures) or "selftest passed")
        return int(bool(failures))
    if not a.report and not a.model:
        ap.error("provide --model to send prompts")
    by_id = {c["id"]: c for c in cases}
    rows = []
    if RESULTS.exists():
        with RESULTS.open() as stream:
            for line in stream:
                r = json.loads(line)
                case = by_id.get(r["id"])
                if case and case["hash"] == r["case_hash"] and (not a.model or r["model"] in a.model):
                    if r["outcome"] != "no_reply":
                        fresh = score(case, r["reply"])[0]  # old replies follow today's rules
                        if fresh != "no_reply":  # no sandbox here: keep what the first run found
                            r["outcome"] = fresh
                    rows.append(r)
    if not a.report:
        run(dict.fromkeys(a.model), cases, rows, a.repeat, a.redo)
    table = list(summarize(rows))
    if a.json:
        print(json.dumps(table))
    else:
        print("model                kind       level right/n accuracy format no_reply median_s")
        for r in table:
            rate = "-" if not r["n"] else f"{r['accuracy']:.1%}"
            print("{model:<20} {kind:<10} {level:>5} {right:>5}/{n:<3} ".format(**r)
                  + f"{rate:>7} {r['format']:>6} {r['no_reply']:>8} {r['median_seconds']:>8.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
