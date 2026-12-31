"""Check a pull request approval signed with William's security key.

An approval is a comment on the PR holding a fixed statement and one SSH signature, nothing else. The signature is the
proof, so it doesn't matter who posted it. A v1 statement names one repository, PR, head commit and base branch; a v2
statement lists up to 20 of them, for one touch. It counts for exactly what it names, for at most a day. Every doubt means "not approved". Standard library only: the merge bot runs it with python3 -I -S.

ssh-keygen checks the signature. It can't demand a touch for a signers file, and a plugged-in key can sign without
one, so the touch flag is read from the signature itself.
"""

import base64
import binascii
import hashlib
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

NAMESPACE = "qf-approve"
PRINCIPAL = "william"
APPLICATION = b"ssh:qf-approve"
KEY_TYPE = b"sk-ssh-ed25519@openssh.com"
KEYGEN = "/usr/bin/ssh-keygen"
MAX_LIFE = 86400
MAX_COMMENT = 4096
MAX_TRIED = 20
WAIT = 120
USER_PRESENT = 0x01
BEGIN, END = "-----BEGIN SSH SIGNATURE-----", "-----END SSH SIGNATURE-----"
STATEMENT = re.compile(
    r"regent-approve v1\n"
    r"repo: (?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\n"
    r"pr: (?P<pr>[1-9][0-9]{0,8})\n"
    r"head: (?P<head>[0-9a-f]{40}|[0-9a-f]{64})\n"
    r"base: (?P<base>[A-Za-z0-9_./-]+)\n"
    r"issued: (?P<issued>[1-9][0-9]{9})\n"
    r"expires: (?P<expires>[1-9][0-9]{9})\n")
LIST = re.compile(
    r"regent-approve v2\n"
    r"(?P<rows>(?:approve: [A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+ [1-9][0-9]{0,8} (?:[0-9a-f]{40}|[0-9a-f]{64}) "
    r"[A-Za-z0-9_./-]+\n){1,20})"
    r"issued: (?P<issued>[1-9][0-9]{9})\n"
    r"expires: (?P<expires>[1-9][0-9]{9})\n")
SIGNATURE_ROOM = 600    # a signature takes about 400 characters of the comment


class Invalid(ValueError):
    """Why something is not an approval."""


def statement(repo, pr, head, base, issued, expires):
    text = (f"regent-approve v1\nrepo: {repo}\npr: {pr}\nhead: {head}\nbase: {base}\n"
            f"issued: {issued}\nexpires: {expires}\n")
    if not STATEMENT.fullmatch(text):
        raise Invalid("a field doesn't fit the statement")
    return text


def list_statement(rows, issued, expires):
    """The statement for one touch that approves several PRs. rows: (repo, pr, head, base)."""
    text = ("regent-approve v2\n" + "".join(f"approve: {repo} {pr} {head} {base}\n" for repo, pr, head, base in rows)
            + f"issued: {issued}\nexpires: {expires}\n")
    if len({(repo, str(pr)) for repo, pr, _, _ in rows}) != len(rows):
        raise Invalid("a pull request is listed twice")
    if not LIST.fullmatch(text) or len(text) > MAX_COMMENT - SIGNATURE_ROOM:
        raise Invalid("a field doesn't fit the statement, or the list is too long")
    return text


def read(body):
    """(statement, signature block, [(repo, pr, head, base)], issued, expires) of a comment. It checks no signature."""
    if len(body) > MAX_COMMENT:
        raise Invalid("too long")
    body = body.replace("\r\n", "\n")
    if found := STATEMENT.match(body):
        rows = [(found["repo"], found["pr"], found["head"], found["base"])]
    elif found := LIST.match(body):
        rows = [tuple(line.split(" ")[1:]) for line in found["rows"].splitlines()]
    else:
        raise Invalid("not a statement")
    return found.group(0), body[found.end():].strip() + "\n", rows, int(found["issued"]), int(found["expires"])


def _string(buf, at):
    """One SSH wire-format string: (bytes, next offset)."""
    end = at + 4 + int.from_bytes(buf[at:at + 4], "big")
    if at + 4 > len(buf) or end > len(buf):
        raise Invalid("cut off")
    return buf[at + 4:end], end


def _decode(text):
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise Invalid("bad base64") from None


def check_signers(text):
    """At least one key, and nothing but his approval keys: right name, namespace, key type and application."""
    keys = 0
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 4 or parts[:3] != [PRINCIPAL, f'namespaces="{NAMESPACE}"', KEY_TYPE.decode()]:
            raise Invalid("a signers line isn't an approval key")
        blob = _decode(parts[3])
        kind, at = _string(blob, 0)
        _, at = _string(blob, at)
        application, at = _string(blob, at)
        if (kind, application, at) != (KEY_TYPE, APPLICATION, len(blob)):
            raise Invalid("a signers line isn't an approval key")
        keys += 1
    if not keys:
        raise Invalid("no approval keys")


def touched(armored):
    """Whether the key says it was touched for this signature. Only meaningful once ssh-keygen accepted it."""
    lines = armored.strip().split("\n")
    if len(lines) < 3 or lines[0] != BEGIN or lines[-1] != END:
        raise Invalid("not one signature block")
    blob = _decode("".join(lines[1:-1]))
    if blob[:10] != b"SSHSIG\x00\x00\x00\x01":
        raise Invalid("not an SSH signature")
    at = 10
    for _ in range(4):  # public key, namespace, reserved, hash algorithm
        _, at = _string(blob, at)
    signature, at = _string(blob, at)
    kind, inner = _string(signature, 0)
    _, inner = _string(signature, inner)
    # After the signature proper: one byte of flags and a four byte counter.
    if at != len(blob) or kind != KEY_TYPE or len(signature) - inner != 5:
        raise Invalid("not a security key signature")
    return bool(signature[inner] & USER_PRESENT)


def check(body, repo, pr, head, base, now, after, signers, keygen=KEYGEN):
    """The signature's sha256 if this comment approves exactly this PR now. Raises Invalid otherwise.

    after: when William last asked for changes, or 0. Compared with the signed issue time, not the comment's own:
    anyone can post an old signature again."""
    text, armored, rows, issued, expires = read(body)
    # The row for this PR, else any: then the first field that differs says why.
    row = next((row for row in rows if row[:2] == (repo, str(pr))), rows[0])
    for name, value, signed in zip(("repo", "pr", "head", "base"), (repo, str(pr), head, base), row, strict=True):
        if signed != value:
            raise Invalid(f"signed for another {name}")
    if not 0 < expires - issued <= MAX_LIFE or not issued <= now < expires:
        raise Invalid("not valid at this time")
    if issued <= after:
        raise Invalid("changes were requested after it")
    if not touched(armored):
        raise Invalid("the key wasn't touched")
    allowed = Path(signers).read_text(encoding="ascii")
    check_signers(allowed)
    with tempfile.TemporaryDirectory(prefix="regent-") as folder:
        # Copies: ssh-keygen must read the same bytes that were checked above.
        signature, keys = Path(folder, "sig"), Path(folder, "signers")
        signature.write_text(armored, encoding="ascii")
        keys.write_text(allowed, encoding="ascii")
        done = subprocess.run(
            [keygen, "-Y", "verify", "-f", str(keys), "-I", PRINCIPAL, "-n", NAMESPACE, "-s", str(signature)],
            input=text.encode(), capture_output=True, timeout=30, check=False)
    if done.returncode:
        raise Invalid("the signature is wrong")
    return hashlib.sha256(armored.encode()).hexdigest()


def approval(comments, repo, pr, head, base, now, after, signers, keygen=KEYGEN):
    """(signature sha256 or None, reasons). comments: bodies, oldest first; only those that claim to approve count."""
    claims = [body for body in comments if isinstance(body, str) and body.startswith("regent-approve ")]
    reasons = []
    for body in reversed(claims[-MAX_TRIED:]):
        try:
            return check(body, repo, pr, head, base, now, after, signers, keygen), reasons
        except Invalid as why:
            reasons.append(str(why))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            reasons.append(type(error).__name__)
    return None, reasons


class Waiting:
    """Holds each approval for two minutes after telling William which PR it is for.

    His key has no screen, so he can't see what a touch signs. The message comes from the bot, which read the PR from
    the signature, and in these minutes he can still request changes. Every pass checks the signature again; only the
    first-seen time is kept on disk. No message, no merge."""

    def __init__(self, state, send, log, clock=time.time):
        self.path, self.off = state / "regent-pending.json", state / "regent.off"
        self.signers = state / "regent.allowed_signers"
        self.send, self.log, self.clock = send, log, clock

    def _rows(self):
        try:
            rows = json.loads(self.path.read_text())
            return {key: row for key, row in rows.items()
                    if isinstance(row, dict) and isinstance(row.get("since"), (int, float))}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError):
            self.log("regent-pending.json is unreadable: every wait starts over")
            return {}

    def _save(self, rows):
        now = self.clock()
        kept = {key: row for key, row in rows.items() if now - row["since"] < 2 * MAX_LIFE}
        part = self.path.with_suffix(".tmp")
        part.write_text(json.dumps(kept))
        part.replace(self.path)

    def why_not(self, pr, repo, base, comments, after):
        """None when a signature approves this PR and its wait is over, else the reason. comments: oldest first."""
        if self.off.exists() or not self.signers.exists():
            return "bill approval required"
        now, head, key = self.clock(), pr["head"]["sha"], f"{repo}#{pr['number']}"
        found, reasons = approval(comments, repo, pr["number"], head, base, now, after, self.signers)
        rows = self._rows()
        if not found:
            if rows.pop(key, None):
                self._save(rows)
            return "bill approval required" + (f" (signature refused: {reasons[0]})" if reasons else "")
        row = rows.get(key)
        if not row or (row.get("head"), row.get("signature")) != (head, found) or not 0 < row["since"] <= now:
            # First a save without this PR: a folder that can't be written must not send a message every pass, and a
            # crash after it must not leave a wait that he was never told about.
            rows.pop(key, None)
            self._save(rows)
            try:
                self.send(f"Approved with your key: {key}, {' '.join(str(pr.get('title')).split())[:120]}\n"
                          f"Commit {head[:12]}. It merges in about {WAIT // 60} minutes. "
                          f"To stop it, request changes: {pr.get('html_url')}/files")
            except Exception as error:   # its text could hold the bot's credential
                return f"approved by key, but the message failed ({type(error).__name__}): not merging"
            self._save({**rows, key: {"head": head, "signature": found, "since": self.clock()}})
            return "approved by key, waiting"
        if now - row["since"] < WAIT:
            return "approved by key, waiting"
        self.log(f"{key} {head[:12]} approved by key, signature {found[:12]}")
        return None
