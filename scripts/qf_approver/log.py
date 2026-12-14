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


def validate_anchor(expect_head, min_seq):
    if not isinstance(expect_head, str) or not re.fullmatch("[0-9a-f]{12,64}", expect_head):
        raise ValueError("invalid expect_head")
    if type(min_seq) is not int or min_seq < 0:
        raise ValueError("invalid min_seq")


class AnchorMismatch(ValueError):
    def __init__(self, message, genesis):
        super().__init__(message)
        self.genesis12 = genesis[:12]


def verify(path, expect_head=None, min_seq=None):
    validate_anchor(ZERO if expect_head is None else expect_head, 0 if min_seq is None else min_seq)
    head = anchored = genesis = ZERO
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
                    raise ValueError(f"expected sequence number {seq}")
                if row["prev"] != head:
                    raise ValueError(f"prev hash mismatch: seq {seq - 1} or {seq} was changed")
                validate(row)
                try:
                    datetime.strptime(row["ts"], TIME_FORMAT)
                except (TypeError, ValueError):
                    raise ValueError("invalid timestamp") from None
                if not re.fullmatch("[0-9a-f]{16}", row["nonce"]):
                    raise ValueError("invalid nonce")
                if row["decision"] not in ("approved", "denied", "blocked"):
                    raise ValueError("invalid decision")
                if not isinstance(row["reason"], str):
                    raise ValueError("invalid reason")
            except (UnicodeError, TypeError, RecursionError, json.JSONDecodeError) as exc:
                raise ValueError(f"bad seq {seq}: invalid record") from exc
            except ValueError as exc:
                raise ValueError(f"bad seq {seq}: {exc}") from exc
            head = hashlib.sha256(raw).hexdigest()
            if seq == 1:
                genesis = head
            if seq == min_seq:
                anchored = head
            decisions = counts.setdefault(row["action"], {})
            decision = row["decision"]
            decisions[decision] = decisions.get(decision, 0) + 1
    if min_seq is not None and seq < min_seq:
        raise AnchorMismatch(f"log has {seq} rows, anchor says at least {min_seq}", genesis)
    # An anchor is "row N's hash was H" (the wrapper records it from its reply). The log may have grown
    # since, so with min_seq the hash is compared at that row; without it, at the last row.
    if min_seq == 0:
        anchored = ZERO
    if expect_head is not None and not (anchored if min_seq is not None else head).startswith(expect_head):
        raise AnchorMismatch(f"head mismatch at seq {min_seq if min_seq is not None else seq}", genesis)
    return {"last_seq": seq, "head_sha256": head, "genesis_sha256": genesis, "counts": counts}


def approved_items(path, sha12):
    """Approved sends whose item_sha256 starts with sha12, read only after the whole chain verifies.

    The caller holds locked(path), so these are the rows verify() just checked.
    """
    if not isinstance(sha12, str) or not re.fullmatch("[0-9a-f]{12}", sha12):
        raise ValueError("invalid sha12")
    verify(path)
    items = []
    with path.open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            item = row["item_sha256"]
            if row["action"] == "send" and row["decision"] == "approved" and isinstance(item, str) \
                    and item.startswith(sha12):
                items.append({key: row[key] for key in ("item_sha256", "dest", "figure")})
    return items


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
            row = json.loads(raw, object_pairs_hook=unique_object)
            if not isinstance(row, dict) or type(row.get("seq")) is not int or row["seq"] < 1:
                raise ValueError("invalid log tail sequence")
            return row["seq"], hashlib.sha256(raw).hexdigest()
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
        raw = json.dumps(row, separators=(",", ":"), allow_nan=False).encode()
        head = hashlib.sha256(raw).hexdigest()[:12]
        genesis = head
        if seq:
            stream.seek(0)
            genesis = hashlib.sha256(stream.readline()[:-1]).hexdigest()[:12]
            stream.seek(0, os.SEEK_END)
        stream.write(raw + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    reply = {key: row[key] for key in ("decision", "seq", "nonce", "reason")}
    return {**reply, "head12": head, "genesis12": genesis}
