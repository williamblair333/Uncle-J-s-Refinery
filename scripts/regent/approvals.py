#!/usr/bin/env python3
# approvals - list every pull request that waits for William, then approve all of them with one touch
"""just approvals: list every pull request that waits for you. just approvals --touch: approve them with one touch.

Only what he saw on the last list is approved, at the commit he saw. The keys, the desk and the merge bot are those of
`just approve`. See docs/regent.md.
"""

import argparse
import json
import os
import shlex
import sys
import tempfile
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import approve  # noqa: E402

REPOS = Path(os.getenv("QF_MERGE_REPOS") or Path(__file__).resolve().parents[2] / "config/qf-drift-repos.txt")
SEEN = Path(os.getenv("REGENT_LIST") or Path.home() / ".local/state/regent/list.json")
MAX_ROWS = 20   # as in regent.py: more don't fit one signed comment
VERSION = "1.0"
# The whole command: a bare `just approvals` works only inside this repo, and he reads the hint anywhere.
COMMAND = f"just -f {shlex.quote(str(Path(__file__).resolve().parents[2] / 'justfile'))} approvals"


def governed():
    """The projects the merge bot looks at. An approval anywhere else would wait for ever."""
    names = (row.partition("#")[0].strip() for row in REPOS.read_text(encoding="utf-8").splitlines())
    return {name if "/" in name else f"bill/{name}" for name in names if name}


def sort_out(repo, number, pr, protected):
    """(group, why). Groups: ready, web (a touch isn't enough), approved, later, quiet (nothing for him)."""
    if pr["merged"] or not pr["open"] or pr["parked"]:
        return "quiet", "it's on hold, closed or merged"
    web = bool(approve.protected_files(pr, protected))
    if pr["tier"] != "critical" and not web:
        return "quiet", "it doesn't need you"
    why = approve.why_not(repo, number, pr, ())
    if why and not (web and why.startswith("It doesn't need you")):
        return "later", why
    waits = any(state != "success" for state in pr["checks"].values())
    if pr["approved"] and not web:
        how = "on the web page" if pr["approved"] == "web" else "with your key"
        return "approved", how + (f", but it waits for its checks: {approve.checks(pr['checks'])}" if waits else "")
    if waits:
        return "later", f"checks: {approve.checks(pr['checks'])}"
    return ("web", "it changes protected files, so a touch isn't enough") if web else ("ready", "")


def gather(protected):
    """({(repo, pr): (group, why, what the desk showed or None)}, projects it couldn't read)"""
    def numbers_of(repo):
        try:
            return approve.ask_desk(do="open", repo=repo)["open"], ""
        except approve.Stop as why:
            if "must be a number" in str(why):      # what a desk says that doesn't know this request
                raise approve.Stop("The desk is older than this command: install it again (docs/regent.md, The desk).") from None
            return [], f"{repo}: {why}"

    def look(key):
        repo, number = key
        try:
            pr = approve.ask_desk(do="show", repo=repo, pr=number)
            if (pr.get("repo"), pr.get("pr")) != key:
                raise approve.Stop("the desk answered about something else")
            return (*sort_out(repo, number, pr, protected), pr)
        except approve.Stop as why:
            return "later", f"it couldn't be read: {why}", None

    approve.desk_version()      # says at once that there is no desk, and not once per project
    repos = sorted(governed())
    print(f"Looking in {len(repos)} projects ...", flush=True)
    with ThreadPoolExecutor(8) as pool:     # the desk looks for requests twice a second, so one by one is slow
        listed = list(pool.map(numbers_of, repos))
        keys = sorted({(repo, number) for repo, (found, _) in zip(repos, listed, strict=True) for number in found})
        return dict(zip(keys, pool.map(look, keys), strict=True)), [why for _, why in listed if why]


def entry(mark, key, pr):
    repo, number = key
    added, removed = (sum(row[side] for row in pr["files"]) for side in ("added", "removed"))
    print(f"{mark} {repo} #{number}: {approve.line(pr['title'])}")
    about = next((text for row in pr["body"].splitlines() if (text := approve.line(row).strip("#*- "))), "")
    if about:
        print("     " + textwrap.shorten(about, 105, placeholder=" ..."))
    print(f"     by {approve.line(pr['author'])}, commit {pr['head'][:12]}, into {approve.line(pr['base'])}, "
          f"files: {len(pr['files'])} (+{added} -{removed}), checks: {approve.checks(pr['checks'])}\n"
          f"     {approve.line(pr['url'])}/files\n")


def others(found):
    web = [(key, pr) for key, (group, _, pr) in found.items() if group == "web"]
    if web:
        print("These change protected files, so a touch isn't enough. Approve each on its page, then run its command:\n")
        for key, pr in web:
            entry("  -", key, pr)
            print(f"     bash ~/qfbg {key[0]} {key[1]} --head {pr['head']}\n")
    for title, wanted in (("Approved already, the merge bot has them", "approved"), ("Not ready for you yet", "later")):
        rows = [(key, why) for key, (group, why, _) in found.items() if group == wanted]
        if rows:
            print(f"{title}:")
            for (repo, number), why in rows:
                print(f"  {repo} #{number}: {' '.join(why.split())}")
            print()


def save(rows):
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=SEEN.parent, prefix=".list-", delete=False, encoding="utf-8") as part:
        json.dump(rows, part)
    Path(part.name).replace(SEEN)


def show_list(found, unread):
    ready = [(key, pr) for key, (group, _, pr) in found.items() if group == "ready"]
    mine = sys.stdin.isatty()   # a session that looks must not change what he saw
    if mine:
        save([[*key, pr["head"], pr["base"]] for key, pr in ready])
    print(f"\nWaiting for your touch: {len(ready)}\n")
    for at, (key, pr) in enumerate(ready, 1):
        entry(f"{at:>3}.", key, pr)
    others(found)
    if unread:
        print("NOT LOOKED AT, because the desk couldn't read them:\n  " + "\n  ".join(unread) + "\n")
    if ready and mine:
        print(f"Read them on their pages. Then one touch approves all of them:\n\n  {COMMAND} --touch\n\n"
              "To leave some out, give their numbers at the end: --skip 2,3")
    elif ready:
        print("Only a list seen in a terminal can be approved: run it there.")
    return 0


def seen():
    try:
        rows = [(str(repo), int(number), str(head), str(base))
                for repo, number, head, base in json.loads(SEEN.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        rows = []
    if not rows:
        raise approve.Stop("There is no list to approve, or nothing on your last list waited for a touch.\n"
                           f"For a new list, run this and read what it shows:\n\n  {COMMAND}")
    return rows


def choose(rows, found, skip):
    """The rows of his last list that are approved now; it shows those and names the rest."""
    take = []
    for at, (repo, number, head, base) in enumerate(rows, 1):
        group, why, pr = found.get((repo, number), ("quiet", "it's closed or merged", None))
        if at in skip:
            why = "you skipped it"
        elif pr and (pr["head"], pr["base"]) != (head, base):
            why = "it changed after you read it"
        elif group == "approved":
            why = f"it's approved already, {why}"
        elif group == "ready" and len(take) == MAX_ROWS:
            why = f"one touch takes {MAX_ROWS} at most; run this again afterwards"
        elif group == "ready":
            entry(f"{at:>3}.", (repo, number), pr)
            take.append((repo, number, head, base))
            continue
        print(f"{at:>3}. LEFT OUT {repo} #{number}: {' '.join(why.split())}\n")
    listed = {row[:2] for row in rows}
    for (repo, number), (group, _, _) in found.items():
        if group == "ready" and (repo, number) not in listed:
            print(f"     LEFT OUT {repo} #{number}: it's new since your list\n")
    return take


def touch_all(rows, skip, sign, dry_run):
    if unknown := sorted(skip - set(range(1, len(rows) + 1))):
        raise approve.Stop(f"Your last list has no number {', '.join(map(str, unknown))}. Nothing was approved.")
    found, _ = gather(sign.PROTECTED)
    print()
    take = choose(rows, found, skip)
    if not take:
        raise approve.Stop("Nothing is left to approve. For a new list:\n\n  " + COMMAND)
    if dry_run:
        print(f"Dry run: here your key would blink once for {len(take)}. Nothing was approved.")
        return 0
    code, comment, _ = sign.signed_list(take, "Ctrl-C = stop, nothing is approved.")
    if code:
        return code
    failed = 0
    for repo, number, _, _ in take:
        try:
            approve.ask_desk(do="post", repo=repo, pr=number, comment=comment)
            print(f"Approved: {repo} #{number}", flush=True)
        except approve.Stop as why:
            failed += 1
            print(f"NOT approved: {repo} #{number}: {why}", flush=True)
    if failed < len(take):
        print("\nYou get a Telegram message for each one. About two minutes later the merge bot merges it, one per project "
              "at a time.\nTo stop one, request changes on its page.")
    return 1 if failed else 0


def numbers(text):
    try:
        return {int(part) for part in text.split(",")}
    except ValueError:
        raise argparse.ArgumentTypeError("give numbers from the list, such as 2,3") from None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="just approvals", description=__doc__.splitlines()[0])
    parser.add_argument("-t", "--touch", action="store_true", help="approve what your last list showed, with one touch")
    parser.add_argument("-s", "--skip", type=numbers, action="append", default=[], metavar="N,N", help="numbers to leave out")
    parser.add_argument("--dry-run", action="store_true", help="with --touch: show what it would approve, no blink")
    parser.add_argument("--check", action="store_true", help="say if the keys and the desk are there; changes nothing")
    parser.add_argument("--version", action="version", version=f"approvals {VERSION}")
    args = parser.parse_args(argv)
    if (args.skip or args.dry_run) and not args.touch:
        parser.error("--skip and --dry-run go with --touch")
    try:
        if args.check:
            return approve.check()
        if args.touch and not args.dry_run and not sys.stdin.isatty():
            raise approve.Stop("Run it yourself in a terminal: you have to see what you approve before your key blinks.")
        rows = seen() if args.touch else None
        sign = approve.load_sign()
        return touch_all(rows, set().union(*args.skip), sign, args.dry_run) if args.touch else show_list(*gather(sign.PROTECTED))
    except approve.Stop as why:
        print(why)
        return 1
    except (KeyboardInterrupt, EOFError):
        print(f"\nStopped. To see what is approved:\n\n  {COMMAND}")
        return 1
    except OSError as error:
        print(f"It didn't work ({type(error).__name__}: {error.strerror}). See docs/regent.md, The desk.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
