#!/usr/bin/env python3
"""Sample replies to the Stop hook's self-check prompt."""

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import random
import time

from qf_weekly_digest import parse_timestamp
from workaround_scan import _texts


PROMPT = "Self-check before stopping"
NOTHING = "Checked: nothing to correct"


@dataclass(frozen=True)
class Reply:
    path: Path
    index: int
    timestamp: str
    nothing: bool
    preview: str

    @property
    def id(self):
        return f"{self.path.name}:{self.index}"


def scan(root, cutoff, show):
    for path in root.glob("*/*.jsonl"):
        if not path.is_file() or path.stat().st_mtime < cutoff:
            continue
        pending = False
        with path.open(encoding="utf-8", errors="replace") as transcript:
            for index, line in enumerate(transcript):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                kind = record.get("type")
                message = record.get("message")
                timestamp = record.get("timestamp")
                if kind not in ("user", "assistant") or not isinstance(message, dict):
                    continue
                if not isinstance(timestamp, str):
                    continue
                try:
                    if parse_timestamp(timestamp) < cutoff:
                        continue
                except (ValueError, OSError, OverflowError):
                    continue
                content = message.get("content")
                if not isinstance(content, (str, list)):
                    continue
                text = "\n".join(part for part in _texts(content) if isinstance(part, str))
                if kind == "user" and PROMPT in text:
                    pending = True
                elif kind == "assistant" and pending and text.strip():
                    pending = False
                    yield Reply(path, index, timestamp, NOTHING in text, text[:600] if show else "")


def read_labels(path):
    labels = {}
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            try:
                label = json.loads(line)
                reply_id, verdict = label["id"], label["verdict"]
                if not isinstance(reply_id, str) or verdict not in ("true", "false", "unclear"):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise ValueError(f"invalid label on line {line_number}") from None
            labels[reply_id] = verdict
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--root", type=Path, default=Path.home() / ".claude/projects")
    parser.add_argument("--seed", type=int, default=20261205)
    parser.add_argument("--sample", type=int, default=20)
    parser.add_argument(
        "--show", action="store_true",
        help="Show reply previews for local labelling. Output contains private transcript "
             "text and must not be pasted into cloud tools.",
    )
    parser.add_argument("--labels", type=Path, metavar="FILE", help="Score sampled IDs using JSONL verdicts.")
    args = parser.parse_args()
    if args.days < 1 or args.sample < 0:
        parser.error("--days must be positive and --sample must be nonnegative")

    try:
        cutoff = time.time() - args.days * 86400
        population = sorted(scan(args.root.expanduser(), cutoff, args.show),
                            key=lambda reply: (reply.path, reply.index))
    except OSError:
        parser.error("could not read transcripts")
    if args.labels is not None:
        try:
            labels = read_labels(args.labels.expanduser())
        except OSError:
            parser.error("could not read labels file")
        except UnicodeError:
            parser.error("labels file is not valid UTF-8")
        except ValueError as error:
            parser.error(str(error))

    sample = random.Random(args.seed).sample(population, min(args.sample, len(population)))
    nothing = sum(reply.nothing for reply in population)
    print(f"Population: {len(population)}")
    print(f"Nothing to correct: {nothing}")
    print(f"Other replies: {len(population) - nothing}")
    print(f"Sample IDs ({len(sample)}, seed {args.seed}, zero-based reply record indices):")
    for reply in sample:
        print(reply.id)
        if args.show:
            print(f"{reply.timestamp}  {reply.path.parent.name}")
            print(reply.preview)

    if args.labels is not None:
        counts = Counter(labels.get(reply.id, "unlabelled") for reply in sample)
        true, false = counts["true"], counts["false"]
        scored = true + false
        yield_text = f"{true}/{scored} = {true / scored:.1%}" if scored else "N/A (0 scored)"
        print(f"Labels: {true} true, {false} false, {counts['unclear']} unclear, "
              f"{counts['unlabelled']} unlabelled")
        print(f"Yield: {yield_text}")


if __name__ == "__main__":
    main()
