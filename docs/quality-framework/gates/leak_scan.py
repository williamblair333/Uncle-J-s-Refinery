"""Scan added diff lines for secrets and report locations without exposing values (gate qf/secret-scan).

Named leak_scan.py because the repo's .gitignore ignores *secret* paths.
"""

import ast
import base64
from bisect import bisect_left
from collections import Counter
from fnmatch import fnmatchcase
from math import log2
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .common import FAIL, PASS, gate_parser, load_config, run_gate
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import FAIL, PASS, gate_parser, load_config, run_gate


PATTERNS = tuple((name, re.compile(pattern)) for name, pattern in (
    ("AWS access key ID", r"\bAKIA[0-9A-Z]{16}\b"),
    ("GitHub token", r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b"),
    ("Anthropic API key", r"\bsk-ant-[A-Za-z0-9\-_]{50,}\b"),
    ("OpenAI API key", r"\bsk-(proj-)?[A-Za-z0-9\-_]{40,}\b"),
    ("Google API key", r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    ("Slack token", r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"),
    ("Stripe key", r"\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{24,}\b"),
    ("1Password service token", r"\bops_[A-Za-z0-9+/=]{40,}\b"),
    # The two secrets this stack actually holds (manager review of #487): the Telegram bot token and Gitea tokens.
    ("Telegram bot token", r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"),
    ("Gitea token in an Authorization header", r"(?i)authorization:\s*token\s+[0-9a-f]{40}\b"),
    ("PEM private key header", r"-----BEGIN\s+(RSA|DSA|EC|OPENSSH|PGP|ENCRYPTED|PRIVATE)(\s+PRIVATE)?\s+KEY-----"),
    ("Gitea/generic 40-hex token assigned to a token-like name", r"""(?i)(token|secret|password|passwd|api[_-]?key)\s*[:=]\s*['"]?[0-9a-f]{40}\b"""),
    ("secret-like assignment", r"""(?i)\b(api[_-]?key|api[_-]?secret|auth[_-]?token|access[_-]?token|secret[_-]?key|private[_-]?key|passphrase)\s*[:=]\s*['"][^'"\s]{12,}['"]"""),
))
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
CANDIDATE = re.compile(r"""(["'])([^"'\r\n]{24,})\1|\b[\w.-]+\s*[:=]\s*([^\s'"]{24,})""")
HEX = re.compile(r"[0-9a-fA-F]+")
PUBLIC_KEY = re.compile(
    r"(?<![\w@.-])(ssh-ed25519|ssh-rsa"
    r"|ecdsa-sha2-nistp(?:256|384|521)"
    r"|sk-ssh-ed25519@openssh\.com"
    r"|sk-ecdsa-sha2-nistp256@openssh\.com)"
    r" ([A-Za-z0-9+/=]+)"
)
# Length-prefixed fields in each public key blob, counting the key type itself.
PUBLIC_KEY_FIELDS = {"ssh-ed25519": 2, "ssh-rsa": 3, "sk-ssh-ed25519@openssh.com": 3,
                     "sk-ecdsa-sha2-nistp256@openssh.com": 4}
# One harmless part of an option list: a bare word, or name=value with a short, plain, lower-case value.
PLAIN_OPTION = re.compile(r"\s*[a-z0-9_.-]{1,23}(=[a-z0-9_.:/-]{0,23})?")
REPLACEMENT_FIELD = re.compile(r"\{[^{}]*\}")
# Punctuation that wraps a token inside prose: (token), 'token', "token", token, token; token.
WRAPPERS = "()[]{}<>\"'`,;:.!?"
# A word of prose: letters only, at least three of them.
PLAIN_WORD = re.compile(r"[A-Za-z]{3,}")
# Words or forms that put a short secret next to them: a header scheme, a credential name, a URL with a password.
CREDENTIAL_WORDS = ("authorization", "bearer", "basic", "token", "password", "passwd", "passphrase", "secret",
                    "api[_-]?key", "apikey", "auth", "credentials?", "private", "key")
CREDENTIAL_CONTEXT = re.compile("(?i)(?<![a-z0-9])(" + "|".join(CREDENTIAL_WORDS) + ")(?![a-z0-9])"
                                + r"|://[^\s/@]*:[^\s/@]*@")
# A credential name directly in front of a value: PASSWORD = "...", client_secret: ..., DB_PASSWORD_PROD := "...",
# password: str = b"...", environ["DB_PASSWORD"] = "...". Not sudo's NOPASSWD and not a shell default
# (${PASSWORD:-...}).
LABEL_NAMES = ("token", "password", "(?<!no)passwd", "passphrase", "secret", "credentials?", "(?<![a-z])pwd",
               "api[_-]?key", "private[_-]?key", "_key")
LABEL = re.compile(
    "(?i)(?:" + "|".join(LABEL_NAMES) + ")"
    r"""(?:[_-]\w{1,20})?["'\]]{0,2}\s{0,4}"""
    r"(?::\s{0,4}\w{1,20}\s{0,4}=|:=|:(?!-)|=)"
    r"""\s{0,4}(?:[rbuf]{1,2}(?=["']))?(["']?)"""
)
# The value of an HTTP Authorization header: one word after its scheme name.
AUTH_VALUE = re.compile(r"(?i)\b(?:bearer|basic)\s{1,4}([^\s\"'`]{24,200})")
# A labelled value that is code fetching the secret, not the secret: $VAR, ${VAR}, $(command), {field}, and,
# outside quotes, call(...) or name.attribute. A regex that starts with a (?...) group is code too.
FETCHED = re.compile(r"\$[({]|\$\w+(?=[\"'/\s]|$)|\{\w*\}|\(\?")
FETCHED_BARE = re.compile(r"[$({\[]|\w+[.(\[]")
# A replacement field that is plainly code: {name}, {a.b[0]!r:>10}. {k!x#y$z} isn't.
CODE_FIELD = re.compile(r"\{[\w.\[\]'\"()]*(?:![rsa])?(?::[\w.<>^+, -]*)?\}")
# A symbol wedged against a letter or digit, as in Amber!9@Quartz#7.
WEDGED = re.compile(r"(?<=[A-Za-z0-9])[!@#$%^&*?~+]")
# Where text changes kind between small letters, capitals and digits. A capital starting a word (Path) isn't one.
KIND_CHANGE = re.compile(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")
ADJACENT = re.compile(r"(?<=[A-Za-z0-9])(?=[A-Za-z0-9])")
UNBROKEN = re.compile(r"[A-Za-z0-9]{24,}")
# HandleLidSwitchExternalPower: words of three to fourteen letters, each starting with its capital.
CAMEL_CASE = re.compile(r"[a-z]{0,14}(?:[A-Z][a-z]{2,13})+")
TOKEN_SHAPED = re.compile(r"[A-Za-z0-9+/_-]{24,}")
PATH_OR_URL = re.compile(
    r"(?:[a-zA-Z][a-zA-Z0-9+.-]*://|(?:[a-zA-Z]:)?[/\\]|(?:\.{1,2}|~)[/\\])\S+"
    r"|[\w.-]+(?:[/\\][\w.-]+){2,}|[\w.-]+[/\\][\w.-]+\.[a-zA-Z0-9]{1,10}"
)


def added_lines(diff):
    path = None
    old_left = new_left = number = 0
    for line in diff.split("\n"):
        if old_left or new_left:
            marker, content = line[:1], line[1:]
            if marker == "+":
                yield path, number, content
            if marker in ("-", " "):
                old_left -= 1
            if marker in ("+", " "):
                number += 1
                new_left -= 1
        elif line.startswith("diff --git "):
            path = None
        elif line.startswith("+++ "):
            name = line[4:].removesuffix("\t")
            if name.startswith('"'):
                name = ast.literal_eval(name).encode("latin-1").decode("utf-8", errors="replace")
            path = name.removeprefix("b/") if name != "/dev/null" else None
        elif path and (match := HUNK.match(line)):
            old_count, start, new_count = match.groups()
            old_left = int(old_count or 1)
            new_left = int(new_count or 1)
            number = int(start)


def strip_public_key(match):
    # The whole blob must parse as that key type: a secret behind or inside a key header is still scored.
    try:
        blob = base64.b64decode(match[2], validate=True)
    except ValueError:
        return match[0]
    fields = []
    while blob:
        end = 4 + int.from_bytes(blob[:4], "big")
        if len(blob) < end or end == 4:
            return match[0]
        fields.append(blob[4:end])
        blob = blob[end:]
    valid = len(fields) == PUBLIC_KEY_FIELDS.get(match[1], 3) and fields[0] == match[1].encode()
    return "" if valid else match[0]


def fetched_or_empty(line, label):
    quote, end = label[1], label.end()
    if not quote:
        return FETCHED_BARE.match(line, end)
    # Two quotes are an empty value; three open a long string.
    empty = line.startswith(quote, end) and not line.startswith(quote * 2, end)
    return empty or FETCHED.match(line, end)


def high_entropy(line):
    for header in AUTH_VALUE.finditer(line):
        if not FETCHED_BARE.match(header[1]) and varied(CODE_FIELD.sub("", header[1]), 4.0):
            return True
    credential = CREDENTIAL_CONTEXT.search(line)
    labels = [label.end() for label in LABEL.finditer(line) if not fetched_or_empty(line, label)]
    for match in CANDIDATE.finditer(line):
        value = match[2] if match[2] is not None else match[3].rstrip(",;)]}")
        # A value right after a credential name can be a passphrase, so variety alone is enough there.
        start = match.start(2) if match[2] is not None else match.start(3)
        for begin in labels[bisect_left(labels, match.start()):bisect_left(labels, start + len(value))]:
            # The first 200 characters decide: a long line with thousands of labels stays quick to scan.
            begin = max(start, begin)
            labelled = PUBLIC_KEY.sub(strip_public_key, line[begin:min(begin + 200, start + len(value))])
            if any(varied(CODE_FIELD.sub("", part), 4.3) for part in re.split(r"\\[nr]", labelled)):
                return True
        # Source strings can encode several separate lines of fixture or config data.
        for segment in re.split(r"\\[nr]", value):
            segment = PUBLIC_KEY.sub(strip_public_key, segment)
            # A sentence or f-string mixes enough distinct characters to pass 4.5 bits as a whole though none
            # of its words does (Stage 1 false blocks, 2026-12-10). Prose (two or more plain words and no
            # credential word) is scored word by word.
            words = segment.split()
            plain = sum(1 for word in words if PLAIN_WORD.fullmatch(word.strip(WRAPPERS)))
            # The whole line counts, so a label outside the quotes (PASSWORD = "...") is seen too.
            prose = plain >= 2 and not credential
            # f29 (2026-12-12): an f-string or format template is code, not a value. Its {...} replacement
            # fields are dropped from the whole-segment score only; every word, braces stripped, is still
            # scored below, so a token placed inside braces is still found.
            template = REPLACEMENT_FIELD.sub("", segment)
            candidates = [] if prose else [template]
            # q153 (2026-12-21): a list of plain options (net=192.0.2.0/24,model=virtio) isn't one value. Every
            # part must be plain; one capital, symbol or long value and the whole is scored as before.
            if (not credential and template.count("=") >= 2
                    and all(PLAIN_OPTION.fullmatch(part) for part in template.split(","))):
                candidates, words = [], segment.split(",")
            for word in words:
                candidates += [word, word.strip(WRAPPERS)]
            if any(random_looking(candidate) for candidate in candidates):
                return True
    return False


def entropy(text):
    return -sum(n / len(text) * log2(n / len(text)) for n in Counter(text).values())


def eligible(text):
    # Same 24-character minimum as before; below ~23 characters nothing can reach 4.5 bits.
    return len(text) >= 24 and not HEX.fullmatch(text) and not PATH_OR_URL.fullmatch(text)


def varied(text, bits=4.5):
    return eligible(text) and entropy(text) >= bits


def scrambled(text, share):
    # Random text changes kind about every other character; words, names and code rarely do.
    changes = len(KIND_CHANGE.findall(text))
    return changes >= 3 and changes >= share * len(ADJACENT.findall(text))


def random_looking(text):
    # 2026-12-22: variety alone can't tell a secret from code, where quotes, $, braces and capitals add up to 4.5 bits
    # too. What sets a secret apart is how often it changes kind, or a long run with no word breaks.
    if not eligible(text):
        return False
    if any(entropy(run) >= 3.8 for run in UNBROKEN.findall(text)
           if not HEX.fullmatch(run) and not CAMEL_CASE.fullmatch(run)):
        return True
    if any(entropy(run) >= 3.9 and scrambled(run, 0.25) for run in TOKEN_SHAPED.findall(text)
           if not HEX.fullmatch(run)):
        return True
    if not varied(text):
        return False
    # A password with symbols: at least three different ones wedged between letters or digits, and no spaces.
    if " " not in text and len(set(WEDGED.findall(text))) >= 3:
        return True
    return any(scrambled(text[i:i + 24], 0.15) for i in range(len(text) - 23))


def scan(diff, paths=(), regexes=()):
    allowed = [re.compile(pattern) for pattern in regexes]
    for path, number, line in added_lines(diff):
        if any(fnmatchcase(path, pattern) for pattern in paths):
            continue
        if any(pattern.search(line) for pattern in allowed):
            continue
        names = [name for name, pattern in PATTERNS if pattern.search(line)]
        if high_entropy(line) and not names:
            names.append("high entropy")
        for name in names:
            yield f"{path}:{number} {name}"


def evaluate(argv, run):
    parser = gate_parser()
    parser.add_argument("--repo-dir", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    args = parser.parse_args(argv)
    settings = load_config(args.config).get("secret_scan", {})
    paths, regexes = settings.get("paths", []), settings.get("regexes", [])
    for values in (paths, regexes):
        if not isinstance(values, list) or not all(isinstance(value, str) and value for value in values):
            raise ValueError("Invalid secret_scan allowlist")
    if any(re.fullmatch(r"[0-9a-fA-F]{4,64}", sha) is None for sha in (args.base_sha, args.head_sha)):
        raise ValueError("Expected Git commit SHAs")
    diff = run(
        ["git", "-C", args.repo_dir, "-c", "core.quotePath=true", "diff", "--unified=0",
         "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/",
         f"{args.base_sha}...{args.head_sha}", "--"],
        capture_output=True,
    )
    if diff.returncode:
        return FAIL, f"git diff failed (exit {diff.returncode})"
    output = diff.stdout
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    findings = list(scan(output, paths, regexes))
    if findings:
        return FAIL, f"{len(findings)} finding(s): {', '.join(findings[:5])}"
    return PASS, "no secrets found in added lines"


def main(argv=None, runner=subprocess.run):
    return run_gate("secret_scan", lambda: evaluate(argv, runner))


if __name__ == "__main__":
    raise SystemExit(main())
