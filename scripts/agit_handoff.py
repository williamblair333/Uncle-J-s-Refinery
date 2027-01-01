#!/usr/bin/env python3
"""Hand a verified branch bundle to agent, to open one AGit PR or update one (--update N).

QF_AGIT_MAILDIR and QF_AGIT_QFMAIL override local delivery paths for tests only.
"""
import argparse
import contextlib
import ctypes
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from urllib.parse import urlsplit


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True, stdin=subprocess.DEVNULL,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode:
        # Git diagnostics can contain the authenticated remote URL.
        raise ValueError(f"git {args[0]} failed")
    return result.stdout.decode("utf-8", "replace").rstrip("\n")


def origin_repo():
    url = git("remote", "get-url", "origin")
    if "://" in url:
        try:
            path = urlsplit(url).path
        except ValueError:
            raise ValueError("invalid origin URL, specify --repo") from None
    else:
        path = url.partition(":")[2]
    return path.strip("/").removesuffix(".git")


def publish(bundle, destination):
    # Linux renameat2 with RENAME_NOREPLACE prevents a same-second collision.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    fd, tmp = tempfile.mkstemp(dir=destination.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            with bundle.open("rb") as source:
                shutil.copyfileobj(source, out)
            out.flush()
            os.fchmod(out.fileno(), 0o660)
            os.fsync(out.fileno())
        if rename(-100, os.fsencode(tmp), -100, os.fsencode(destination), 1):
            raise ValueError("cannot publish bundle (destination exists or rename failed)")
    finally:
        Path(tmp).unlink(missing_ok=True)


def clean_install_note(base, head):
    """Refuse install, hook or settings changes without a clean install pass; return a note for the PR body.

    Only for a repo that has the installer test. The base is asked, so a branch can't remove the test to get by.
    """
    # --full-tree: without it git looks for the path below the current folder, finds nothing, and the check is skipped.
    if not git("ls-tree", "--full-tree", "--name-only", base, "--", "scripts/clean-install-gate.sh"):
        return ""
    import gitea_pr  # beside this script; most hand-offs never need it

    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        allowed, note = gitea_pr._check_clean_machine_gate(base, head)
    if not allowed:
        raise ValueError(" ".join(said.getvalue().split()) or "no clean install pass")
    return note


def pr_number(text):
    if not re.fullmatch(r"#?[1-9][0-9]*", text, re.ASCII):
        raise argparse.ArgumentTypeError("expected a PR number")
    return int(text.lstrip("#"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--body-file", type=Path)
    parser.add_argument("--branch")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--repo")
    parser.add_argument("--from", dest="sender")
    parser.add_argument("--note", default="")
    parser.add_argument("--topic", help="AGit topic (default: the branch slug)")
    parser.add_argument("--update", type=pr_number, metavar="PR",
                        help="update this PR; its topic must be the one it was opened with")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    maildir = Path(os.getenv("QF_AGIT_MAILDIR", "/srv/qf-mail/to-agent")).absolute()
    mailer = Path(os.getenv("QF_AGIT_QFMAIL", "/srv/qf-mail/bin/qfmail")).absolute()
    if not args.title.strip() or args.title.splitlines() != [args.title]:
        raise ValueError("title must be nonempty and on one line")
    if not maildir.is_dir() or not os.access(maildir, os.W_OK | os.X_OK):
        raise ValueError("mail directory missing or unwritable")
    if not mailer.is_file() or not os.access(mailer, os.X_OK):
        raise ValueError("qfmail missing or not executable")

    remote, _, base_branch = args.base.partition("/")
    if not base_branch or remote not in git("remote").splitlines():
        raise ValueError("base must be REMOTE/BRANCH")
    try:
        git("fetch", "--", remote)
    except ValueError:
        print("warning: fetch failed, base may be stale", file=sys.stderr)

    branch = args.branch or git("branch", "--show-current")
    if not branch:
        raise ValueError("detached HEAD requires --branch")
    if branch in ("main", "master", base_branch, args.base):
        raise ValueError("cannot hand off main, master or the base branch")
    if git("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=untracked"):
        raise ValueError("uncommitted changes to tracked files")
    repo = args.repo or origin_repo()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII):
        raise ValueError("expected OWNER/NAME, specify --repo")
    ref = f"refs/heads/{branch}"
    git("check-ref-format", ref)
    head = git("rev-parse", "--verify", ref)
    base = git("rev-parse", "--verify", f"refs/remotes/{args.base}")
    count = git("rev-list", "--count", f"{base}..{head}")
    if count == "0":
        raise ValueError("no commits ahead of base")
    stat = git("diff", "--shortstat", f"{base}...{head}", "--").strip() or "0 files changed"
    slug = re.sub("[^a-z0-9]+", "-", branch.lower()).strip("-")[:41] or "branch"
    topic = slug if args.topic is None else args.topic
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", topic, re.ASCII):
        raise ValueError("topic must be lowercase letters, digits and dashes")
    if args.update:
        request = f"""Please update AGit PR #{args.update} on {repo}. Don't open a new one.
Check first that the PR is open and that its topic is the one below. If not, report to the manager."""
    else:
        request = f"Please open one AGit PR on {repo}."
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    dest = maildir / f"{repo.split('/')[1]}-{slug}-{stamp}.bundle"
    sender = args.sender or f"a bill session in {git('rev-parse', '--show-toplevel')}"
    body = args.body_file.read_text(encoding="utf-8") if args.body_file else ""
    body += clean_install_note(base, head)

    with tempfile.TemporaryDirectory() as directory:
        bundle = Path(directory) / "branch.bundle"
        git("bundle", "create", str(bundle), f"{base}..{ref}")
        git("bundle", "verify", str(bundle))
        if git("bundle", "list-heads", str(bundle)) != f"{head} {ref}":
            raise ValueError("branch changed during bundling")
        with bundle.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        message = f"""{request}
Verify the bundle and read the diff first. Report a refusal to the manager.
Report the PR number and later the merge, both with the head SHA.

Bundle: {dest}
SHA256: {digest}
Branch: {branch}
Head: {head}
Base: {args.base} {base}
Commits: {count}
Diff: {stat}
Topic: {topic}
Title: {args.title}
Requested by: {sender}
Note: {args.note}

PR body:
{body}"""
        data = message.encode()
        if len(data) >= 65536:
            raise ValueError("mail body must be under 64 KiB")
        if os.path.lexists(dest):
            raise ValueError("bundle already exists")
        if args.dry_run:
            print(message)
            return
        letter = Path(directory) / "request.txt"
        letter.write_bytes(data)
        publish(bundle, dest)
        try:
            sent = subprocess.run([mailer, "send", slug, letter], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            dest.unlink()
            raise ValueError("qfmail send failed") from None
        print(dest, head, sent.stdout.decode(errors="replace").strip(), sep="\n")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(str(error).splitlines()[0])
    except OSError as error:
        sys.exit(error.strerror or "file operation failed")
