"""Ordered action records and byte-exact SHA-256 chain verification."""
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
from contextlib import contextmanager
from datetime import UTC, datetime

ZERO = "0" * 64
FIELDS = ("action", "figure", "invention", "dest", "cost_usd", "item_sha256")
ORDER = ("ts", "seq", *FIELDS, "decision", "reason", "nonce", "wrapper", "prev")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def validate(data):
    for key in ("action", "figure", "dest", "item_sha256", "wrapper"):
        if not isinstance(data[key], str):
            raise ValueError(f"invalid {key}")
    if data["action"] not in ("publish", "send", "spend", "wipe", "print"):
        raise ValueError("invalid action")
    if not re.fullmatch("[a-z0-9][a-z0-9._-]{0,63}", data["figure"]):
        raise ValueError("invalid figure")
    if type(data["invention"]) is not bool:
        raise ValueError("invalid invention")
    if data["dest"] not in ("patentengine", "attorney", "gallery", "other"):
        raise ValueError("invalid dest")
    if not re.fullmatch("[a-z0-9][a-z0-9._/-]{0,31}", data["wrapper"]):
        raise ValueError("invalid wrapper")
    if not re.fullmatch("[0-9a-f]{64}", data["item_sha256"]):
        raise ValueError("invalid item_sha256")
    cost = data["cost_usd"]
    if type(cost) not in (int, float) or cost < 0 or (
        isinstance(cost, float) and not math.isfinite(cost)
    ):
        raise ValueError("invalid cost_usd")


def verify(path):
    head = ZERO
    counts = {}
    seq = 0
    with path.open("rb") as stream:
        for seq, line in enumerate(stream, 1):
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("incomplete line")
                raw = line[:-1]
                row = json.loads(raw.decode(), object_pairs_hook=unique_object)
                if not isinstance(row, dict) or tuple(row) != ORDER:
                    raise ValueError("invalid record fields")
                if type(row["seq"]) is not int or row["seq"] != seq:
                    raise ValueError(f"expected {seq}, found {row['seq']}")
                if row["prev"] != head:
                    raise ValueError("prev hash mismatch")
                validate(row)
                datetime.strptime(row["ts"], TIME_FORMAT)
                if not re.fullmatch("[0-9a-f]{16}", row["nonce"]):
                    raise ValueError("invalid nonce")
                if row["decision"] not in ("approved", "denied", "blocked"):
                    raise ValueError("invalid decision")
                if not isinstance(row["reason"], str):
                    raise ValueError("invalid reason")
            except (ValueError, TypeError, RecursionError) as exc:
                raise ValueError(f"bad seq {seq}: {exc}") from exc
            head = hashlib.sha256(raw).hexdigest()
            decisions = counts.setdefault(row["action"], {})
            decision = row["decision"]
            decisions[decision] = decisions.get(decision, 0) + 1
    return {"last_seq": seq, "head_sha256": head, "counts": counts}


def private_opener(path, flags):
    return os.open(path, flags | os.O_CREAT, 0o600)


@contextmanager
def locked(path):
    with open(path.with_name(path.name + ".lock"), "a", opener=private_opener) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def tail(stream):
    end = stream.seek(0, os.SEEK_END)
    if not end:
        return 0, ZERO
    size = 4096
    while True:
        start = max(0, end - size)
        stream.seek(start)
        chunk = stream.read()
        if not chunk.endswith(b"\n"):
            raise ValueError("incomplete log tail")
        prefix, sep, raw = chunk[:-1].rpartition(b"\n")
        if sep or not start:
            return json.loads(raw)["seq"], hashlib.sha256(raw).hexdigest()
        size *= 2


def append(path, request, decision, reason):
    with locked(path), open(path, "a+b", opener=private_opener) as stream:
        seq, prev = tail(stream)
        row = {
            "ts": datetime.now(UTC).strftime(TIME_FORMAT),
            "seq": seq + 1,
            **{key: request[key] for key in FIELDS},
            "decision": decision,
            "reason": reason,
            "nonce": secrets.token_hex(8),
            "wrapper": request["wrapper"],
            "prev": prev,
        }
        stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    return {key: row[key] for key in ("decision", "seq", "nonce", "reason")}
