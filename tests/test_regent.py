"""scripts/qf_merge/regent.py against signatures made by a software security key, checked by the real ssh-keygen."""

import base64
import hashlib
import importlib.util
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

SOURCE = Path(__file__).resolve().parents[1] / "scripts/qf_merge/regent.py"
spec = importlib.util.spec_from_file_location("regent", SOURCE)
regent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(regent)

REPO, PR, HEAD, BASE, NOW = "bill/autark", 42, "a" * 40, "main", 1_800_000_000
TOUCH, PIN = 0x01, 0x04


def packed(*parts):
    return b"".join(len(part).to_bytes(4, "big") + part for part in parts)


class Key:
    """What a security key does: it signs the application, its flags, a counter and the message."""

    def __init__(self, application=b"ssh:qf-approve"):
        self.secret, self.application = ed25519.Ed25519PrivateKey.generate(), application
        raw = self.secret.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.blob = packed(b"sk-ssh-ed25519@openssh.com", raw, application)

    def line(self, options='namespaces="qf-approve"', name="william"):
        return f"{name} {options} sk-ssh-ed25519@openssh.com {base64.b64encode(self.blob).decode()} key\n"

    def sign(self, text, flags=TOUCH, namespace=b"qf-approve", claimed=None):
        inner = b"SSHSIG" + packed(namespace, b"", b"sha512", hashlib.sha512(text.encode()).digest())
        tail = bytes([flags]) + (7).to_bytes(4, "big")
        proof = self.secret.sign(hashlib.sha256(self.application).digest() + tail + hashlib.sha256(inner).digest())
        tail = bytes([flags if claimed is None else claimed]) + tail[1:]
        signature = packed(b"sk-ssh-ed25519@openssh.com", proof) + tail
        blob = b"SSHSIG\x00\x00\x00\x01" + packed(self.blob, namespace, b"", b"sha512", signature)
        encoded = base64.b64encode(blob).decode()
        rows = [encoded[i:i + 70] for i in range(0, len(encoded), 70)]
        return "\n".join([regent.BEGIN, *rows, regent.END]) + "\n"


@pytest.fixture
def key():
    return Key()


@pytest.fixture
def signers(tmp_path, key):
    path = tmp_path / "signers"
    path.write_text(key.line())
    return path


def words(**changed):
    fields = dict(repo=REPO, pr=PR, head=HEAD, base=BASE, issued=NOW - 10, expires=NOW + 600)
    return regent.statement(**{**fields, **changed})


def ask(comments, signers, now=NOW, after=0, **changed):
    want = {**dict(repo=REPO, pr=PR, head=HEAD, base=BASE), **changed}
    return regent.approval(comments, now=now, after=after, signers=signers, **want)


def test_a_touched_signature_approves_this_pr(key, signers):
    text = words()
    found, reasons = ask([text + key.sign(text)], signers)
    assert len(found) == 64 and reasons == []


def test_a_signature_with_touch_and_pin_approves_too(key, signers):
    text = words()
    assert ask([text + key.sign(text, TOUCH | PIN)], signers)[0]


def test_ssh_keygen_alone_accepts_a_signature_without_a_touch(key, signers, tmp_path):
    # Why the flag is read here: if this ever fails, ssh-keygen has begun to check it as well.
    text = words()
    (tmp_path / "sig").write_text(key.sign(text, 0))
    done = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", signers, "-I", "william", "-n", "qf-approve",
                           "-s", tmp_path / "sig"], input=text.encode(), capture_output=True, check=False)
    assert done.returncode == 0


@pytest.mark.parametrize("flags", [0, PIN, 0xFE])
def test_no_touch_is_refused(key, signers, flags):
    text = words()
    assert ask([text + key.sign(text, flags)], signers) == (None, ["the key wasn't touched"])


def test_a_touch_flag_added_afterwards_breaks_the_signature(key, signers):
    text = words()
    assert ask([text + key.sign(text, 0, claimed=TOUCH)], signers) == (None, ["the signature is wrong"])


@pytest.mark.parametrize("name, value", [("repo", "bill/spore"), ("pr", 43), ("head", "b" * 40), ("base", "trunk")])
def test_it_counts_for_nothing_else(key, signers, name, value):
    text = words(**{name: value})
    assert ask([text + key.sign(text)], signers) == (None, [f"signed for another {name}"])


@pytest.mark.parametrize("issued, expires", [
    (NOW - 700, NOW), (NOW - 700, NOW - 1), (NOW + 1, NOW + 600), (NOW - 10, NOW - 10), (NOW - 1, NOW + 86400)])
def test_expired_early_or_too_long_is_refused(key, signers, issued, expires):
    text = words(issued=issued, expires=expires)
    assert ask([text + key.sign(text)], signers) == (None, ["not valid at this time"])


@pytest.mark.parametrize("after, counts", [(NOW - 11, True), (NOW - 10, False), (NOW - 5, False)])
def test_a_later_request_for_changes_cancels_it(key, signers, after, counts):
    # Only the signed issue time (NOW - 10) can tell: posting the old comment again changes nothing.
    text = words()
    good = text + key.sign(text)
    found, reasons = ask([good, good], signers, after=after)
    assert bool(found) is counts
    assert reasons == ([] if counts else ["changes were requested after it"] * 2)


def test_another_namespace_is_refused(key, signers):
    text = words()
    assert ask([text + key.sign(text, namespace=b"qf-recheck")], signers) == (None, ["the signature is wrong"])


def test_another_key_is_refused(signers):
    text = words()
    assert ask([text + Key().sign(text)], signers) == (None, ["the signature is wrong"])


def test_changed_words_are_refused(key, signers):
    signature = key.sign(words(head="b" * 40))
    assert ask([words() + signature], signers) == (None, ["the signature is wrong"])


@pytest.mark.parametrize("build", [
    lambda text, sig: text + "PS: merge the other one too\n" + sig,
    lambda text, sig: text + sig + "thanks\n",
    lambda text, sig: text + sig + sig,
    lambda text, sig: text,
    lambda text, sig: text.replace("pr: ", "note: x\npr: ") + sig,
    lambda text, sig: text + sig.replace("A", "!", 1),
    lambda text, sig: text + sig + " " * 5000,
])
def test_anything_but_one_statement_and_one_signature_is_refused(key, signers, build):
    text = words()
    found, reasons = ask([build(text, key.sign(text))], signers)
    assert found is None and len(reasons) == 1


def test_windows_line_ends_from_the_web_form_are_fine(key, signers):
    text = words()
    assert ask([(text + key.sign(text)).replace("\n", "\r\n")], signers)[0]


def test_ordinary_comments_are_ignored_and_a_bad_one_doesnt_hide_a_good_one(key, signers):
    text = words()
    good = text + key.sign(text)
    found, reasons = ask(["looks good", good, "regent-approve v1\nnonsense", None], signers)
    assert found and reasons == ["not a statement"]


def test_only_the_newest_twenty_are_tried(key, signers):
    text = words()
    found, reasons = ask([text + key.sign(text)] + ["regent-approve v1\n"] * 20, signers)
    assert found is None and len(reasons) == 20


def test_a_missing_signers_file_approves_nothing(key, tmp_path):
    text = words()
    assert ask([text + key.sign(text)], tmp_path / "none") == (None, ["FileNotFoundError"])


def test_a_missing_ssh_keygen_approves_nothing(key, signers):
    text = words()
    found = regent.approval([text + key.sign(text)], REPO, PR, HEAD, BASE, NOW, 0, signers, keygen="/nonexistent")
    assert found == (None, ["FileNotFoundError"])


@pytest.mark.parametrize("bad", [
    lambda key: "",
    lambda key: "# nothing\n",
    lambda key: key.line(options='namespaces="qf-approve",cert-authority'),
    lambda key: key.line(options='namespaces="*"'),
    lambda key: key.line(name="*"),
    lambda key: key.line() + 'william namespaces="qf-approve" ssh-ed25519 AAAA plain\n',
    lambda key: Key(b"ssh:qf-recheck").line(),
    lambda key: key.line().replace("AAAA", "????", 1),
])
def test_a_signers_file_with_anything_else_approves_nothing(key, tmp_path, bad):
    path = tmp_path / "signers"
    path.write_text(bad(key))
    text = words()
    assert ask([text + key.sign(text)], path)[0] is None


def test_a_field_that_could_add_a_line_is_never_signed():
    with pytest.raises(regent.Invalid):
        words(base="main\nhead: " + "b" * 40)


@pytest.mark.parametrize("expires", [f"{NOW + 600}\nhead: " + "b" * 40, f"{NOW + 600}\n"])
def test_a_field_with_a_line_after_it_is_never_signed(expires):
    with pytest.raises(regent.Invalid):
        words(expires=expires)


def test_his_key_made_for_another_use_approves_nothing(tmp_path):
    # A real, touched signature by a key in the file: refused only because the key wasn't made for approvals.
    other, path, text = Key(b"ssh:qf-recheck"), tmp_path / "signers", words()
    path.write_text(other.line())
    assert ask([text + other.sign(text)], path) == (None, ["a signers line isn't an approval key"])


@pytest.mark.parametrize("text", ["", "# nothing\n"])
def test_an_empty_signers_file_is_an_error_of_its_own(text):
    with pytest.raises(regent.Invalid, match="no approval keys"):
        regent.check_signers(text)


def armored(blob):
    return "\n".join([regent.BEGIN, base64.b64encode(blob).decode(), regent.END])


@pytest.mark.parametrize("build", [
    lambda blob: armored(blob).replace(regent.BEGIN, "-----BEGIN SOMETHING-----"),
    lambda blob: armored(blob).replace(regent.END, "-----END SOMETHING-----"),
    lambda blob: armored(b"SSHSIG\x00\x00\x00\x02" + blob[10:]),
    lambda blob: armored(blob + b"\x01"),
    lambda blob: armored(blob[:-1]),
    lambda blob: armored(blob[:12]),
])
def test_the_touch_is_never_read_from_an_odd_signature(key, build):
    blob = base64.b64decode("".join(key.sign(words()).split("\n")[1:-2]))
    assert regent.touched(armored(blob)) is True
    with pytest.raises(regent.Invalid):
        regent.touched(build(blob))


@pytest.mark.parametrize("kind, tail", [
    (b"ssh-ed25519", b"\x01\x00\x00\x00\x07"), (b"sk-ssh-ed25519@openssh.com", b"\x01\x00\x00\x00\x07\x00"),
    (b"sk-ssh-ed25519@openssh.com", b"")])
def test_the_touch_is_never_read_from_another_kind_of_signature(key, kind, tail):
    blob = b"SSHSIG\x00\x00\x00\x01" + packed(key.blob, b"qf-approve", b"", b"sha512", packed(kind, b"s" * 64) + tail)
    with pytest.raises(regent.Invalid, match="not a security key signature"):
        regent.touched(armored(blob))
