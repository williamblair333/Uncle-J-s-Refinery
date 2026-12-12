"""Sampled re-check of figures in a pull request (QF 3.4).

Rules:
- One in five changed figures is re-checked (at least one when any changed).
- The draw is seeded by sha256 of repo, PR, base and a runner-made random nonce.
- The nonce is created on the first run for a (repo, PR, base) and then reused.
- Figures drawn earlier stay drawn while they remain in the PR (sticky).
- Only figures never seen in this PR's history are drawn from again.
- After any FAIL in a PR's history, every figure is checked.
- The JSONL ledger is the source of truth and is append-only.
- The Markdown log is a byte-exact render of the ledger's first L lines.
- A log that is behind the ledger is fine; an edited or ahead log is not.
- Nonces and free-text reasons never appear in the Markdown log.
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
_HEADER_RE = re.compile(r"<!-- qf-recheck ledger lines=(\d+) sha256=([0-9a-f]{64}) -->")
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


def _parse(data):
    recs = []
    for raw in data.splitlines():
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
        except ValueError as exc:
            raise RecheckError("unreadable ledger line") from exc
        if not isinstance(rec, dict):
            raise RecheckError("ledger line is not an object")
        recs.append(rec)
    return recs


def _find_nonce(recs, repo, pr, base):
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
            f.write(b"\n")
    f.write((json.dumps(record, sort_keys=True) + "\n").encode())
    f.flush()
    os.fsync(f.fileno())


class Ledger:
    def __init__(self, path):
        self.path = path

    def read(self):
        try:
            with open(self.path, "rb") as f:
                # Shared lock: never read a line an appender is halfway through writing.
                fcntl.flock(f, fcntl.LOCK_SH)
                return _parse(f.read())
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
            _write_record(f, {"kind": "nonce", "repo": repo, "pr": pr, "base": base,
                              "nonce": n, "ts": int(time.time())})
            return n


def plan(entries, repo, pr, base, nonce, population):
    population = sorted(set(population))
    seed = make_seed(repo, pr, base, nonce)
    hist = [e for e in entries
            if e.get("kind") == "check" and e.get("repo") == repo and e.get("pr") == pr]
    if not population:
        return {"mode": "none", "sample": [], "seed": seed, "fresh": []}
    seen = set()
    drawn = set()
    for e in hist:
        seen.update(e.get("population") or [])
        if e.get("figure") is not None:
            drawn.add(e["figure"])
    fresh = sorted(set(population) - seen)
    if any(e.get("verdict") == "FAIL" for e in hist):
        return {"mode": "full", "sample": population, "seed": seed, "fresh": fresh}
    sticky = drawn & set(population)
    extra = draw(fresh, seed, sample_size(len(fresh)))
    sample = sorted(sticky | set(extra))
    if not sample:
        sample = draw(population, seed, 1)
    return {"mode": "sample", "sample": sample, "seed": seed, "fresh": fresh}


def outcome(answer):
    bad = ("ERROR", "malformed")
    if not isinstance(answer, dict):
        return bad
    vals = [answer.get(k) for k in ("numerals", "exploded", "sheet")]
    code = answer.get("code")
    if any(v not in _ANSWERS for v in vals) or code not in REASON_CODES:
        return bad
    if "unsure" in vals:
        return ("FAIL", "unsure")
    if "no" in vals:
        return ("FAIL", code) if code in FAIL_CODES else bad
    return ("PASS", "-")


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
    when = datetime.fromtimestamp(rec["ts"], timezone.utc).strftime("%Y-%m-%d %H:%M")
    cells = [when, _cell(rec.get("pr")), _cell(rec.get("base"), 12), _cell(rec.get("head"), 12),
             _cell(rec.get("nonce"), 12), _cell(rec.get("seed"), 12), _cell(rec.get("n")),
             _cell(rec.get("k")), _cell(rec.get("figure")), _cell(rec.get("checker")),
             _cell(rec.get("numerals")), _cell(rec.get("exploded")), _cell(rec.get("sheet")),
             _cell(rec.get("verdict")), _cell(rec.get("code")), _cell(rec.get("prompt"), 12)]
    return "| " + " | ".join(cells) + " |"


def _render_bytes(data):
    lines = data.splitlines(keepends=True)
    digest = hashlib.sha256(data).hexdigest()
    out = ["# QF re-check log", "",
           f"<!-- qf-recheck ledger lines={len(lines)} sha256={digest} -->", "",
           "| " + " | ".join(_COLUMNS) + " |",
           "|" + "|".join(["---"] * len(_COLUMNS)) + "|"]
    out += [render_row(r) for r in _parse(data) if r.get("kind") == "check"]
    return "".join(line + "\n" for line in out)


def render_log(path):
    with open(path, "rb") as f:
        return _render_bytes(f.read())


def check_log(text, ledger_path):
    bad = (False, "log-mismatch")
    if not text.strip():
        return (True, "-")
    m = _HEADER_RE.search(text)
    if not m:
        return bad
    count, digest = int(m.group(1)), m.group(2)
    try:
        with open(ledger_path, "rb") as f:
            lines = f.read().splitlines(keepends=True)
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
    """Get or create the PR+BASE nonce, then print the draw as JSON. Writes only the nonce record."""
    ledger = Ledger(args.ledger)
    paths = [line for line in args.changed.read_text().splitlines() if line]
    nonce = ledger.nonce(args.repo, args.pr, args.base)
    result = plan(ledger.read(), args.repo, args.pr, args.base, nonce, figures_changed(paths, args.root))
    result.update(nonce=nonce, population=figures_changed(paths, args.root))
    print(json.dumps(result, sort_keys=True))
    return 0


def _cmd_record(args):
    """Append one check record (a JSON object on stdin) after checking its fields."""
    rec = json.loads(args.record.read_text())
    if not isinstance(rec, dict) or rec.get("kind") != "check":
        raise RecheckError("record must be a check object")
    if rec.get("verdict") not in ("PASS", "FAIL", "ERROR") or rec.get("code") not in REASON_CODES:
        raise RecheckError("record has a bad verdict or code")
    rec.setdefault("ts", int(time.time()))
    Ledger(args.ledger).append(rec)
    return 0


def _cmd_render_log(args):
    """Print the repo copy of the log (for `just recheck-log`)."""
    sys.stdout.write(render_log(args.ledger))
    return 0


def _cmd_check_log(args):
    """Exit 0 when the repo copy is a prefix snapshot of the ledger, 1 otherwise. Prints only the code."""
    text = args.log.read_text() if args.log.exists() else ""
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
    except (RecheckError, OSError, ValueError) as exc:
        # Only the error type and our own fixed message: never record or file contents.
        print(f"ERROR {type(exc).__name__}: {exc if isinstance(exc, RecheckError) else 'input error'}",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
