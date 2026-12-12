"""Sampled re-check of figures in a pull request (QF 3.4).

Rules:
- One in five changed figures is re-checked (at least one when any changed).
- The draw is seeded by sha256 of repo, PR, base and a runner-made random nonce.
- The nonce is created on the first run for a (repo, PR, base) and then reused.
- Each draw is written to the ledger before any review starts, so an interrupted run loses nothing.
- Figures drawn earlier stay drawn while they remain in the PR (sticky).
- Figures new to this PR are drawn 1 in 5 among themselves; the sample is topped up to 1 in 5 of the
  whole population if earlier draws left the PR.
- A figure whose latest check anywhere in the repo is FAIL is always in the sample.
- After any FAIL in a PR's history, every figure in that PR is checked.
- Every ledger record is schema-checked; a bad or torn ledger is an error, never skipped.
- The JSONL ledger is the source of truth and is append-only.
- The Markdown log is a byte-exact render of the ledger's first L lines.
- A log that is behind the ledger is fine; an edited or ahead log is not.
- The log shows only a 12-hex nonce prefix; free-text reasons never appear in it.
"""
import fcntl
import hashlib
import json
import math
import os
import random
import re
import sys
import time
import tomllib
from datetime import datetime, timezone

REASON_CODES = frozenset({
    "-", "numeral-missing", "numeral-extra", "part-unlabelled", "exploded-incomplete",
    "sheet-1.84", "unsure", "checker-down", "malformed", "no-figures", "no-spec",
    "log-mismatch", "pin-mismatch",
})
FAIL_CODES = REASON_CODES - {"-", "no-figures", "unsure", "checker-down", "malformed",
                             "log-mismatch", "pin-mismatch", "no-spec"}
_ANSWERS = {"yes", "no", "unsure"}
_HEADER_RE = re.compile(r"<!-- qf-recheck ledger lines=(\d{1,9}) sha256=([0-9a-f]{64}) -->")
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_REPO_RE = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_SHA_RE = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_NONCE_RE = re.compile(r"[0-9a-f]{32}")
_SEED_RE = re.compile(r"[0-9a-f]{64}")
_CHECKER_RE = re.compile(r"heretic@[0-9a-f]{12}")
_TERNARY = frozenset({"yes", "no", "unsure", "-"})
_VERDICTS = frozenset({"PASS", "FAIL", "ERROR"})
_KEYS = {
    "nonce": frozenset({"kind", "repo", "pr", "base", "nonce", "ts"}),
    "draw": frozenset({"kind", "repo", "pr", "base", "head", "ts", "population", "sample", "mode"}),
    "check": frozenset({"kind", "repo", "pr", "base", "head", "ts", "nonce", "seed", "n", "k",
                        "population", "figure", "checker", "numerals", "exploded", "sheet",
                        "verdict", "code", "prompt", "reason"}),
}
_COLUMNS = ["when", "pr", "base", "head", "nonce", "seed", "n", "k", "figure", "checker",
            "numerals", "exploded", "sheet", "verdict", "code", "prompt"]


class RecheckError(Exception):
    pass


def figures_changed(paths, root="figures"):
    names = set()
    prefix = root + "/"
    for p in paths:
        if not p.startswith(prefix):
            continue
        parts = p[len(prefix):].split("/")
        if len(parts) >= 2 and parts[0]:
            if not _NAME_RE.fullmatch(parts[0]):
                raise RecheckError("bad figure name")
            names.add(parts[0])
    return sorted(names)


def sample_size(n):
    return 0 if n == 0 else max(1, math.ceil(n / 5))


def make_seed(repo, pr, base, nonce):
    return hashlib.sha256(f"qf-recheck/2|{repo}|{pr}|{base}|{nonce}".encode()).hexdigest()


def draw(population, seed_hex, k):
    if k == 0:
        return []
    return sorted(random.Random(int(seed_hex, 16)).sample(sorted(population), k))


def _lines(data):
    """LF-terminated chunks, plus a final unterminated chunk if any."""
    return re.findall(rb"[^\n]*\n|[^\n]+\Z", data)


def _read_bytes(path):
    with open(path, "rb") as f:
        # Shared lock: never read a line an appender is halfway through writing.
        fcntl.flock(f, fcntl.LOCK_SH)
        return f.read()


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_str(x, rx):
    return isinstance(x, str) and rx.fullmatch(x) is not None


def _names(x):
    return isinstance(x, list) and all(_is_str(v, _NAME_RE) for v in x)


def _sorted_unique(x):
    return _names(x) and x == sorted(set(x))


def validate_record(rec):
    kind = rec.get("kind") if isinstance(rec, dict) else None
    if not isinstance(kind, str) or kind not in _KEYS:
        raise RecheckError("bad record")
    bad = RecheckError(f"bad {kind} record")
    keys = _KEYS[kind]
    required = keys - {"reason"}
    if not required <= set(rec) or not set(rec) <= keys:
        raise bad
    ok = (_is_str(rec["repo"], _REPO_RE)
          and _is_int(rec["pr"]) and 1 <= rec["pr"] <= 10 ** 9
          and _is_str(rec["base"], _SHA_RE)
          and _is_int(rec["ts"]) and 0 <= rec["ts"] < 2 ** 33)
    if ok and kind == "nonce":
        ok = _is_str(rec["nonce"], _NONCE_RE)
    elif ok and kind == "draw":
        ok = (_is_str(rec["head"], _SHA_RE) and _sorted_unique(rec["population"])
              and _sorted_unique(rec["sample"]) and set(rec["sample"]) <= set(rec["population"])
              and isinstance(rec["mode"], str) and rec["mode"] in ("none", "sample", "full"))
    elif ok:
        ok = (_is_str(rec["head"], _SHA_RE) and _is_str(rec["nonce"], _NONCE_RE)
              and _is_str(rec["seed"], _SEED_RE)
              and _is_int(rec["n"]) and rec["n"] >= 0 and _is_int(rec["k"]) and rec["k"] >= 0
              and _names(rec["population"])
              and (rec["figure"] is None or _is_str(rec["figure"], _NAME_RE))
              and isinstance(rec["checker"], str)
              and (rec["checker"] in ("-", "william") or _CHECKER_RE.fullmatch(rec["checker"]))
              and all(isinstance(rec[f], str) and rec[f] in _TERNARY
                      for f in ("numerals", "exploded", "sheet"))
              and isinstance(rec["verdict"], str) and rec["verdict"] in _VERDICTS
              and isinstance(rec["code"], str) and rec["code"] in REASON_CODES
              and isinstance(rec["prompt"], str)
              and (rec["prompt"] == "-" or _SEED_RE.fullmatch(rec["prompt"]))
              and ("reason" not in rec or isinstance(rec["reason"], str)))
    if not ok:
        raise bad


def _parse(data):
    recs = []
    for raw in _lines(data):
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise RecheckError("unreadable ledger line") from exc
        if not isinstance(rec, dict):
            raise RecheckError("ledger line is not an object")
        recs.append(rec)
    return recs


def _find_nonce(recs, repo, pr, base):
    for r in recs:
        validate_record(r)
    for r in recs:
        if (r.get("kind") == "nonce" and r.get("repo") == repo
                and r.get("pr") == pr and r.get("base") == base):
            return r.get("nonce")
    return None


def _write_record(f, record):
    f.seek(0, os.SEEK_END)
    if f.tell() > 0:
        f.seek(-1, os.SEEK_END)
        last = f.read(1)
        f.seek(0, os.SEEK_END)
        if last != b"\n":
            raise RecheckError("ledger has a torn last line")
    f.write((json.dumps(record, sort_keys=True) + "\n").encode())
    f.flush()
    os.fsync(f.fileno())


class Ledger:
    def __init__(self, path):
        self.path = path

    def read(self):
        try:
            return _parse(_read_bytes(self.path))
        except FileNotFoundError:
            return []

    def append(self, record):
        with open(self.path, "a+b") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            _write_record(f, record)

    def find_nonce(self, repo, pr, base):
        return _find_nonce(self.read(), repo, pr, base)

    def nonce(self, repo, pr, base, rand=os.urandom):
        with open(self.path, "a+b") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            found = _find_nonce(_parse(f.read()), repo, pr, base)
            if found is not None:
                return found
            n = rand(16).hex()
            rec = {"kind": "nonce", "repo": repo, "pr": pr, "base": base,
                   "nonce": n, "ts": int(time.time())}
            validate_record(rec)
            _write_record(f, rec)
            return n


def plan(entries, repo, pr, base, nonce, population):
    # Nonce records are validated where they are read (find_nonce/nonce); they carry no plan data.
    for e in entries:
        if not (isinstance(e, dict) and e.get("kind") == "nonce"):
            validate_record(e)
    pop = set(population)
    seed = make_seed(repo, pr, base, nonce)
    hist = [e for e in entries if e.get("repo") == repo and e.get("pr") == pr]
    draws = [e for e in hist if e["kind"] == "draw"]
    checks = [e for e in hist if e["kind"] == "check"]
    seen = set()
    drawn = set()
    for e in draws:
        seen.update(e["population"])
        drawn.update(e["sample"])
    if any(e["verdict"] == "FAIL" for e in checks) and pop:
        return {"mode": "full", "sample": sorted(pop), "seed": seed, "fresh": sorted(pop - seen)}
    last = {}
    for e in entries:
        if e["kind"] == "check" and e["repo"] == repo and e["figure"] is not None:
            last[e["figure"]] = e["verdict"]
    repo_failed = {f for f, v in last.items() if v == "FAIL"}
    if not pop:
        return {"mode": "none", "sample": [], "seed": seed, "fresh": []}
    sticky = drawn & pop
    fresh = sorted(pop - seen)
    extra = draw(fresh, seed, sample_size(len(fresh)))
    sample = sticky | set(extra) | (repo_failed & pop)
    target = sample_size(len(pop))
    if len(sample) < target:
        sample |= set(draw(sorted(pop - sample), seed, target - len(sample)))
    return {"mode": "sample", "sample": sorted(sample), "seed": seed, "fresh": fresh}


def outcome(answer):
    bad = ("ERROR", "malformed")
    if not isinstance(answer, dict):
        return bad
    vals = [answer.get(k) for k in ("numerals", "exploded", "sheet")]
    code = answer.get("code")
    if not all(isinstance(v, str) for v in vals + [code]):
        return bad
    if any(v not in _ANSWERS for v in vals) or code not in REASON_CODES:
        return bad
    if "unsure" in vals:
        return ("FAIL", "unsure")
    if "no" in vals:
        return ("FAIL", code) if code in FAIL_CODES else bad
    return ("PASS", "-") if code == "-" else bad


def pin_ok(figdir, file, manifest, key):
    try:
        data = (figdir / file).read_bytes()
        with open(figdir / manifest, "rb") as f:
            value = tomllib.load(f)
        for part in key.split("."):
            value = value[part]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return isinstance(value, str) and hashlib.sha256(data).hexdigest() == value


def _cell(value, width=None):
    if value is None:
        return "-"
    text = str(value)
    return text[:width] if width else text


def render_row(rec):
    validate_record(rec)
    if rec["kind"] != "check":
        raise RecheckError("bad check record")
    when = datetime.fromtimestamp(rec["ts"], timezone.utc).strftime("%Y-%m-%d %H:%M")
    cells = [when, _cell(rec.get("pr")), _cell(rec.get("base"), 12), _cell(rec.get("head"), 12),
             _cell(rec.get("nonce"), 12), _cell(rec.get("seed"), 12), _cell(rec.get("n")),
             _cell(rec.get("k")), _cell(rec.get("figure")), _cell(rec.get("checker")),
             _cell(rec.get("numerals")), _cell(rec.get("exploded")), _cell(rec.get("sheet")),
             _cell(rec.get("verdict")), _cell(rec.get("code")), _cell(rec.get("prompt"), 12)]
    return "| " + " | ".join(cells) + " |"


def _render_bytes(data):
    lines = _lines(data)
    digest = hashlib.sha256(data).hexdigest()
    recs = _parse(data)
    for r in recs:
        # Nonce records carry nothing rendered; they are validated where they are read.
        if r.get("kind") != "nonce":
            validate_record(r)
    out = ["# QF re-check log", "",
           f"<!-- qf-recheck ledger lines={len(lines)} sha256={digest} -->", "",
           "| " + " | ".join(_COLUMNS) + " |",
           "|" + "|".join(["---"] * len(_COLUMNS)) + "|"]
    out += [render_row(r) for r in recs if r.get("kind") == "check"]
    return "".join(line + "\n" for line in out)


def render_log(path):
    return _render_bytes(_read_bytes(path))


def check_log(text, ledger_path):
    bad = (False, "log-mismatch")
    if text is None:
        return (True, "-")
    m = _HEADER_RE.search(text)
    if not m:
        return bad
    count, digest = int(m.group(1)), m.group(2)
    try:
        lines = _lines(_read_bytes(ledger_path))
    except OSError:
        return bad
    if len(lines) < count:
        return bad
    prefix = b"".join(lines[:count])
    if hashlib.sha256(prefix).hexdigest() != digest:
        return bad
    try:
        return (True, "-") if _render_bytes(prefix) == text else bad
    except RecheckError:
        return bad


def _cmd_plan(args):
    """Get or create the PR+BASE nonce, record the draw once, print only mode/sample/n/k."""
    ledger = Ledger(args.ledger)
    paths = [line for line in args.changed.read_text().splitlines() if line]
    population = figures_changed(paths, args.root)
    nonce = ledger.nonce(args.repo, args.pr, args.base)
    entries = ledger.read()
    p = plan(entries, args.repo, args.pr, args.base, nonce, population)
    rec = {"kind": "draw", "repo": args.repo, "pr": args.pr, "base": args.base, "head": args.head,
           "ts": int(time.time()), "population": population, "sample": p["sample"],
           "mode": p["mode"]}
    validate_record(rec)
    with open(args.ledger, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        same = [r for r in _parse(f.read()) if r.get("kind") == "draw"
                and all(r.get(k) == rec[k] for k in ("repo", "pr", "base", "head"))]
        if not (same and all(same[-1].get(k) == rec[k] for k in ("population", "sample", "mode"))):
            _write_record(f, rec)
    print(json.dumps({"mode": p["mode"], "sample": p["sample"], "n": len(population),
                      "k": len(p["sample"])}, sort_keys=True))
    return 0


def _cmd_record(args):
    """Append one check record (a JSON object in a file) after checking its fields."""
    try:
        rec = json.loads(args.record.read_text())
    except RecursionError as exc:
        raise RecheckError("unreadable record") from exc
    if isinstance(rec, dict):
        rec.setdefault("ts", int(time.time()))
    validate_record(rec)
    if rec["kind"] != "check":
        raise RecheckError("record must be a check object")
    Ledger(args.ledger).append(rec)
    return 0


def _cmd_render_log(args):
    """Print the repo copy of the log (for `just recheck-log`)."""
    sys.stdout.write(render_log(args.ledger))
    return 0


def _cmd_check_log(args):
    """Exit 0 when the repo copy is a prefix snapshot of the ledger, 1 otherwise. Prints only the code."""
    text = None
    if args.log.exists():
        try:
            text = args.log.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            print("log-mismatch")
            return 1
    ok, code = check_log(text, args.ledger)
    print(code if not ok else "ok")
    return 0 if ok else 1


def main(argv=None):
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--changed", type=Path, required=True, help="file with one changed path per line")
    p.add_argument("--root", default="figures")
    p.set_defaults(func=_cmd_plan)
    p = sub.add_parser("record")
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--record", type=Path, required=True, help="file holding one check record as JSON")
    p.set_defaults(func=_cmd_record)
    p = sub.add_parser("render-log")
    p.add_argument("--ledger", type=Path, required=True)
    p.set_defaults(func=_cmd_render_log)
    p = sub.add_parser("check-log")
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--log", type=Path, required=True)
    p.set_defaults(func=_cmd_check_log)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RecheckError, OSError, ValueError, RecursionError, TypeError) as exc:
        # Only the error type and our own fixed message: never record or file contents.
        print(f"ERROR {type(exc).__name__}: {exc if isinstance(exc, RecheckError) else 'input error'}",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
