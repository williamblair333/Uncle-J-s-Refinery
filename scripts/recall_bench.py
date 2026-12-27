#!/usr/bin/env python3
"""Seed and score known-item probes against Refinery's retrieval indexes."""

import argparse
import ast
from datetime import date
from decimal import Decimal, InvalidOperation
import io
import json
import os
from pathlib import Path
import random
import re
import selectors
import subprocess
import sys
import tempfile
import time
import tokenize

from offline_smoke import MCPClient, ROOT, SERVERS
from recall_bench_lib import PHRASE_RUN, WORD, hit_at_k, phrase_is_clean, recall


TARGETS = {
    "code": ("jcodemunch", "search_symbols", "resolve_repo", "file"),
    "docs": ("jdocmunch", "search_sections", "doc_resolve_repo", "doc_path"),
    # Natural questions about random sections of the docs in use, written without the section's own wording. The exact
    # phrases above reward word search only, so a change to docs search has to be judged on both (2026-12-26).
    "docs-paraphrase": ("jdocmunch", "search_sections", "doc_resolve_repo", "doc_path"),
    "memory": ("memweave", "memory_search", None, "path"),
    # Hand-written paraphrases of memory chunks (no shared rare phrase), scored beside the seeded exact phrases so a
    # change to memweave's hybrid weights can't trade one kind of query for the other unseen (2026-12-06).
    "memory-paraphrase": ("memweave", "memory_search", None, "path"),
}
TRACKED = {
    "code": (":(glob)scripts/**/*.py",),
    "docs": (":(glob)docs/**/*.md", ":(glob)*.md"),
}
PROBE_ID = re.compile(r"(?:code|docs|memory)-[0-9]+")
WORD_SPAN = re.compile(WORD)
HISTORY_PATH = Path("state/recall-history.jsonl")
BASELINE_PATH = Path("bench/recall-baseline.json")
BASELINE_MAX_DROP = Decimal("0.10")
HISTORY_METRICS = {target: target.replace("-", "_") for target in TARGETS}
DEFAULT_MAX_DROP = Decimal("0.05")
MEMORY_STORE = Path("~/.uncle-j-memory/memory")
MAX_GONE = Decimal("0.25")


def probe_path(root, target):
    filename = f"recall-probes-{target}.json"
    if target.startswith("memory"):
        return Path.home() / ".local/state/quality-framework" / filename
    return root / "bench" / filename


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temp = Path(stream.name)
        try:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def python_prose(source):
    """Yield Python comments and actual module, class and function docstrings."""
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                yield token.string
    except (tokenize.TokenError, SyntaxError):
        pass
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            docstring = ast.get_docstring(node, clean=False)
            if docstring:
                yield docstring


def candidate_phrases(prose):
    for match in PHRASE_RUN.finditer(prose):
        run = match.group()
        words = list(WORD_SPAN.finditer(run))
        # Overlapping windows keep candidate volume proportional to corpus size.
        for start in range(0, len(words) - 3, 3):
            end = words[min(start + 5, len(words) - 1)].end()
            phrase = run[words[start].start():end]
            if phrase_is_clean(phrase):
                yield phrase.casefold()


def build_probes(root, target, corpus, n, seed):
    if target == "memory":
        directory = corpus.expanduser().resolve()
        if not directory.is_dir():
            raise ValueError("memory corpus directory is missing")
        paths = sorted(directory.rglob("*"))
    else:
        directory = root
        tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *TRACKED[target]], cwd=root)
        paths = [root / os.fsdecode(name) for name in tracked.split(b"\0") if name]

    documents = []
    candidates = set()
    for path in paths:
        if path.resolve() != path or not path.is_file():
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        if "\0" in source:
            continue
        name = path.name if target == "memory" else path.relative_to(root).as_posix()
        documents.append((name, source.casefold()))
        passages = python_prose(source) if target == "code" else (source,)
        for passage in passages:
            candidates.update(candidate_phrases(passage))

    # Each file was read once. Check the complete cached content, including code
    # outside comments and docstrings, for every selected candidate.
    phrases = sorted(candidates)
    random.Random(seed).shuffle(phrases)
    probes = []
    for phrase in phrases:
        siblings = []
        for name, content in documents:
            if phrase in content:
                siblings.append(name)
                if len(siblings) > 3:
                    break
        if 1 <= len(siblings) <= 3:
            probes.append({
                "id": f"{target}-{len(probes) + 1:03d}",
                "phrase": phrase,
                "expect": sorted(set(siblings)),
            })
            if len(probes) == n:
                break
    return probes


# memweave's store has one writer (sync_memory.sh, run by every stack-repo Stop hook): a search in that window comes
# back "database is locked". memory_search already retries; if the lock outlasts its budget, try the call again a few
# times here. Every retry is counted in LOCK_RETRIES so a run that needed them says so. 2026-12-06, q40.
LOCK_RETRY_SLEEPS = (2.0, 4.0, 8.0)
LOCK_RETRIES = {"count": 0}


def tool_call(client, name, arguments, sleeps=LOCK_RETRY_SLEEPS):
    for attempt in range(len(sleeps) + 1):
        client.deadline = time.monotonic() + 30
        result = client.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise ValueError(f"{name} returned an MCP error")
        payload = result.get("structuredContent")
        if payload is None:
            payload = json.loads(next(block["text"] for block in result["content"]
                                      if block["type"] == "text"))
        if isinstance(payload, dict):
            LOCK_RETRIES["count"] += int(payload.get("retries", 0) or 0)  # retries the server already did
        locked = (isinstance(payload, dict) and payload.get("error") == "search_failed"
                  and "locked" in str(payload.get("detail", "")))
        if locked and attempt < len(sleeps):
            LOCK_RETRIES["count"] += 1
            time.sleep(sleeps[attempt])
            continue
        break
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError(f"{name} returned a search or index error")
    return payload


def normalize_path(root, target, path):
    path = Path(path.replace("\\", "/"))
    if target.startswith("memory"):
        return path.name
    absolute = Path(os.path.abspath(root / path))
    return absolute.relative_to(root).as_posix() if absolute.is_relative_to(root) else None


def default_index_root(root):
    if not (root / ".git").is_file():
        return root
    git_dir, common_dir = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
        cwd=root, text=True,
    ).splitlines()
    return Path(common_dir).parent if git_dir != common_dir else root


def score_target(root, target, probes, k, commands, index_root=None):
    server, search, resolver, field = TARGETS[target]
    with selectors.DefaultSelector() as selector, subprocess.Popen(
        commands[server], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            client = MCPClient(process, selector, time.monotonic() + 30)
            client.request("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "recall-bench", "version": "1.0"},
            })
            client.send("notifications/initialized")
            if not any(tool["name"] == search for tool in client.request("tools/list")["tools"]):
                raise ValueError(f"tool unavailable: {search}")
            result_root = root
            args = {"k": k}
            if resolver:
                result_root = index_root if index_root is not None else default_index_root(root)
                index = tool_call(client, resolver, {"path": str(result_root)})
                if index.get("indexed") is False or index.get("is_indexed") is False:
                    raise ValueError(f"{result_root} is not indexed; index it for {target} and retry")
                if not index.get("repo") or index.get("ambiguous"):
                    raise ValueError(f"could not resolve the {target} index for {result_root}")
                # format=json: jcodemunch otherwise answers in its compact "#MUNCH/1" text encoding (first real
                # run, 2026-12-05), which isn't JSON. Servers that don't know the key ignore it.
                args = {"repo": index["repo"], "max_results": k, "format": "json"}

            missed = []
            for probe in probes:
                rows = tool_call(client, search, {**args, "query": probe["phrase"]})["results"]
                ranked = (normalize_path(result_root, target, row[field]) for row in rows)
                expected = [normalize_path(root, target, path) for path in probe["expect"]]
                if not hit_at_k(ranked, (path for path in expected if path is not None), k):
                    missed.append(probe["id"])
            return missed
        finally:
            process.kill()


def split_gone(target, probes):
    """Memory probes whose file has left the store, apart from the rest.

    The nightly export removes sessions that turn out to be private, so no search can find them. Many gone at once
    is a loss, not housekeeping, and must not pass as a better score.
    """
    store = MEMORY_STORE.expanduser()
    if not target.startswith("memory") or not store.is_dir():
        return probes, []
    kept = [probe for probe in probes if any((store / Path(name).name).is_file() for name in probe["expect"])]
    gone = [probe["id"] for probe in probes if probe not in kept]
    if len(gone) > MAX_GONE * len(probes):
        raise ValueError(f"{len(gone)} of {len(probes)} probes point at files that left the memory store")
    return kept, gone


def compare_baseline(scores, baseline):
    missing = scores.keys() - baseline.keys()
    if missing:
        print(f"Missing baseline for {', '.join(sorted(missing))}. Run with --update-baseline at k=5.")
        return 2
    regressions = [
        target for target, score in scores.items()
        if Decimal(str(score["recall"])) < Decimal(str(baseline[target]["recall"])) - BASELINE_MAX_DROP
    ]
    for target in regressions:
        print(f"REGRESSION {target}: {baseline[target]['recall']:.2%} -> {scores[target]['recall']:.2%}")
    return int(bool(regressions))


def compare_history(root, max_drop):
    try:
        history = (root / HISTORY_PATH).read_text(encoding="utf-8")
        lines = [line for line in history.splitlines() if line.strip()]
    except FileNotFoundError:
        lines = []
    except (OSError, UnicodeError) as error:
        print(f"Recall bench: could not read history ({error})", file=sys.stderr)
        return 2
    if not lines:
        print("Recall bench: no baseline in run history")
        return 0

    try:
        entries = [json.loads(line, parse_float=Decimal) for line in lines[-2:]]
        if any(not isinstance(entry, dict) for entry in entries):
            raise ValueError("history entries must be JSON objects")
        current = entries[-1]
        previous = entries[0] if len(entries) == 2 else {}
        try:
            baseline = json.loads((root / BASELINE_PATH).read_text(encoding="utf-8"), parse_float=Decimal)
        except FileNotFoundError:
            baseline = {}
        if not isinstance(baseline, dict):
            raise ValueError("baseline must be a JSON object")

        drops = []
        baseline_drops = []
        compared = False
        for target, metric in HISTORY_METRICS.items():
            if metric not in current:
                continue
            after = Decimal(str(current[metric]))
            if not 0 <= after <= 1:
                raise ValueError(f"invalid current recall for {target}")
            if metric in previous:
                compared = True
                before = Decimal(str(previous[metric]))
                if not 0 <= before <= 1:
                    raise ValueError(f"invalid previous recall for {target}")
                if before - after > max_drop:
                    drops.append(f"{target} {before:.2%} → {after:.2%}")
            if target in baseline:
                compared = True
                pinned = Decimal(str(baseline[target]["recall"]))
                if not 0 <= pinned <= 1:
                    raise ValueError(f"invalid baseline recall for {target}")
                if pinned - after > BASELINE_MAX_DROP:
                    baseline_drops.append(f"{target} {pinned:.2%} → {after:.2%}")
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as error:
        print(f"Recall bench: could not compare history ({error})", file=sys.stderr)
        return 2

    regressions = []
    if drops:
        regressions.append(f"drop > {max_drop:.1%}: {', '.join(drops)}")
    if baseline_drops:
        regressions.append(f"below baseline by > {BASELINE_MAX_DROP:.1%}: {', '.join(baseline_drops)}")
    if regressions:
        print(f"Recall bench regression: {'; '.join(regressions)}")
        return 3
    if compared:
        print("Recall bench: no regression")
    elif len(entries) < 2:
        print("Recall bench: no baseline in run history")
    else:
        print("Recall bench: no baseline for shared metrics")
    return 0


def run(args, root, commands):
    selected = (args.target,) if args.target else tuple(TARGETS)
    index_root = args.index_root.expanduser().resolve() if args.index_root is not None else None
    baseline_path = root / BASELINE_PATH
    baseline = json.loads(baseline_path.read_text()) if baseline_path.is_file() else {}
    if not args.update_baseline and any(target not in baseline for target in selected):
        return compare_baseline(dict.fromkeys(selected), baseline)

    scores = {}
    for target in selected:
        LOCK_RETRIES["count"] = 0
        try:
            probes = json.loads(probe_path(root, target).read_text(encoding="utf-8"))
            if not probes or any(not PROBE_ID.fullmatch(probe["id"]) for probe in probes):
                raise ValueError("empty probe set or invalid probe IDs")
            probes, gone = split_gone(target, probes)
            missed = score_target(root, target, probes, args.k, commands, index_root)
        except (OSError, ValueError, KeyError, TypeError, StopIteration,
                subprocess.CalledProcessError) as error:
            if target.startswith("memory"):
                # Only split_gone's own message is safe to print: others can quote a private file.
                reason = f" ({error})" if "left the memory store" in str(error) else ""
                print(f"{target}: could not score probes{reason}. Check the private seed file and Memweave index.",
                      file=sys.stderr)
            else:
                print(f"{target}: could not score probes ({error})", file=sys.stderr)
            return 2
        count = len(probes)
        hits = count - len(missed)
        score = recall(hits, count)
        scores[target] = {"recall": score, "probes": count, "date": date.today().isoformat()}
        print(f"{target}: probes={count} hits={hits} recall@{args.k}={score:.2%}")
        print(f"{target}: missed IDs: {', '.join(missed) or 'none'}")
        if gone:
            print(f"{target}: left out, file no longer in the store: {', '.join(gone)}")
        if LOCK_RETRIES["count"]:
            print(f"{target}: {LOCK_RETRIES['count']} search(es) retried while memweave's store was locked by a sync")
        LOCK_RETRIES["count"] = 0

    if args.record_history:
        entry = {"date": date.today().isoformat(), "event": "recall bench run"}
        entry.update({HISTORY_METRICS[target]: score["recall"] for target, score in scores.items()})
        try:
            history_path = root / HISTORY_PATH
            history_path.parent.mkdir(parents=True, exist_ok=True)
            with history_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry) + "\n")
        except OSError as error:
            print(f"Recall bench: could not record history ({error})", file=sys.stderr)
            return 2
        print(f"history: recorded {entry['date']}")

    if args.update_baseline:
        write_json(baseline_path, {**baseline, **scores})
        return 0
    return compare_baseline(scores, baseline)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def drop_fraction(value):
    try:
        fraction = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("expected a number from 0 to 1") from None
    if not fraction.is_finite() or not 0 <= fraction <= 1:
        raise argparse.ArgumentTypeError("expected a number from 0 to 1")
    return fraction


def main(argv=None, *, root=ROOT, commands=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    seed = subparsers.add_parser("seed")
    seed.add_argument("--target", choices=[t for t in TARGETS if not t.endswith("-paraphrase")], required=True)
    seed.add_argument("--n", type=positive_int, default=50)
    seed.add_argument("--seed", type=int, default=20261205)
    seed.add_argument("--corpus", type=Path, default=MEMORY_STORE)
    seed.add_argument("--output", type=Path, help="Override the private memory probe destination")
    score = subparsers.add_parser("run")
    score.add_argument("--target", choices=TARGETS)
    score.add_argument("--k", type=positive_int, default=5)
    score.add_argument("--index-root", type=Path,
                       help="Checkout to resolve in the indexes (defaults to the main checkout)")
    score.add_argument("--update-baseline", action="store_true")
    score.add_argument("--record-history", action="store_true",
                       help="Append all four recall@5 scores to run history")
    compare = subparsers.add_parser("compare", help="Compare latest recall with the previous run and pinned baseline")
    compare.add_argument("--max-drop", type=drop_fraction, default=DEFAULT_MAX_DROP)
    args = parser.parse_args(argv)
    root = root.resolve()
    if args.command == "compare":
        return compare_history(root, args.max_drop)
    if args.command == "run":
        if args.update_baseline and args.k != 5:
            parser.error("--update-baseline requires --k 5")
        if args.record_history and (args.target or args.k != 5):
            parser.error("--record-history requires all targets at --k 5")
        return run(args, root, commands or {name: spec[0] for name, spec in SERVERS.items()})

    target = args.target
    if args.output and target != "memory":
        parser.error("--output is only available for memory")
    output = (args.output or probe_path(root, target)).expanduser().resolve()
    if target == "memory" and (
        output.is_relative_to(root) or any(
            (parent / ".git").is_file() or (parent / ".git/HEAD").is_file()
            for parent in output.parents
        )
    ):
        parser.error("refusing to write memory probes inside a repository")
    try:
        probes = build_probes(root, target, args.corpus, args.n, args.seed)
        if not probes:
            raise ValueError("no distinctive phrases found")
        write_json(output, probes)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"{target}: seeding failed ({error})", file=sys.stderr)
        return 2
    print(f"{target}: seeded {len(probes)} of {args.n} requested probes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
