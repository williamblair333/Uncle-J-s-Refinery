"""qf-approve snapshot: turn a CI-checked figure into a sealed, never-replaced copy (QF 3.5).

approved/FIGURE/SHA12/ is the only thing qf-send will send. A figure is "checked" only when the PR that last
changed it on main was merged, and that PR head's newest "QF figure" and "QF recheck" statuses are success AND
were made by Actions: empty creator (a status POSTed with a user token carries that user; verified 12-12) and a
target_url under this repo's actions runs (a token POST can set any URL, so it isn't enough alone). The figure's
tree on main must also equal the PR head's, so nothing changed after the check.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request

CONTEXTS = ("QF figure / figure (pull_request)", "QF recheck / recheck (pull_request)")
FIGURE_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


class Refused(Exception):
    """A check didn't positively pass; nothing was written."""


def git(repo, *args, data=False):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=120)
    if result.returncode != 0:
        raise Refused(f"git {args[0]} failed")
    return result.stdout if data else result.stdout.decode().strip()


def token(gitea):
    value = os.environ.get("GITEA_TOKEN", "").strip()
    if value:
        return value
    # The token key is NOT derived from `gitea`: bill's gitea.home.arpa store entry holds a
    # secret the API rejects (401, 2026-12-18); the working token sits under 10.0.0.100:3000.
    protocol = os.environ.get("QF_GITEA_CRED_PROTOCOL", "http")
    host = os.environ.get("QF_GITEA_CRED_HOST", "10.0.0.100:3000")
    result = subprocess.run(["git", "credential", "fill"], input=f"protocol={protocol}\nhost={host}\n\n",
                            capture_output=True, text=True, timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    for line in result.stdout.splitlines():
        if line.startswith("password="):
            return line.removeprefix("password=")
    raise Refused("no Gitea token")


def api(gitea, slug, path, auth):
    request = urllib.request.Request(f"{gitea}/api/v1/repos/{slug}/{path}", headers={"Authorization": f"token {auth}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except Exception:
        # The token must never reach an error message.
        raise Refused(f"Gitea API request failed: {path.split('?')[0]}") from None


def checked_head(gitea, slug, auth, commit):
    pr = api(gitea, slug, f"commits/{commit}/pull", auth)
    if not isinstance(pr, dict) or pr.get("merged") is not True:
        raise Refused("the PR that last changed this figure isn't merged")
    head = (pr.get("head") or {}).get("sha")
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise Refused("PR head unreadable")
    statuses, page = [], 1
    while True:
        batch = api(gitea, slug, f"commits/{head}/statuses?limit=50&page={page}", auth)
        if not isinstance(batch, list):
            raise Refused("statuses unreadable")
        statuses += batch
        if len(batch) < 50:
            break
        page += 1
    def from_actions(url):
        # Gitea Actions writes target_url relative ("/bill/anatomy-lab/actions/runs/2075/jobs/8030", seen on
        # anatomy-lab PR #26, 2026-12-13); accept that or the absolute form, under this repo's runs only.
        path = url[len(gitea):] if url.startswith(gitea + "/") else url
        # No `..`, no percent-escapes (an encoded `..`), and nothing ahead of the runs path (`?`/`#` tricks
        # can't move it, since the prefix must come first).
        return (path.startswith(f"/{slug}/actions/runs/") and ".." not in path.split("/")
                and "%" not in path and "//" not in path)

    for context in CONTEXTS:
        mine = [s for s in statuses if isinstance(s, dict) and s.get("context") == context]
        newest = max(mine, key=lambda s: s.get("id") if isinstance(s.get("id"), int) else -1, default=None)
        if (newest is None or newest.get("status") != "success" or newest.get("creator")
                or not from_actions(str(newest.get("target_url") or ""))):
            raise Refused(f"gate PASS not from CI: {context}")
    return pr["number"], head


def manifest(root):
    # Same algorithm as qf-send's stage_copy, so its re-hash of this snapshot matches SHA12.
    lines = []
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                lines.append(f"{path.relative_to(root)}\0{hashlib.file_digest(stream, 'sha256').hexdigest()}\n")
    if not lines:
        raise Refused("figure has no files")
    return hashlib.sha256("".join(sorted(lines)).encode()).hexdigest()


def extract(archive, figure, stage):
    prefix = f"figures/{figure}/"
    with tarfile.open(fileobj=archive) as tar:
        for member in tar.getmembers():
            if not member.name.startswith(prefix) or member.name == prefix.rstrip("/"):
                continue
            rel = Path(member.name[len(prefix):])
            if rel.is_absolute() or ".." in rel.parts:
                raise Refused("bad path in archive")
            if member.isdir():
                (stage / rel).mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, open(stage / rel, "xb") as out:
                    shutil.copyfileobj(src, out)
            else:
                raise Refused("symlink or special file in figure")


def seal(stage, target):
    try:
        os.mkdir(target, 0o700)
    except FileExistsError:
        raise Refused(f"already approved: {target.name}") from None
    try:
        _fill(stage, target)
    except BaseException:
        # Only this run made the folder: take it back out so a retry isn't refused as "already approved".
        for path in [target, *target.rglob("*")]:
            if path.is_dir():
                path.chmod(0o700)
        shutil.rmtree(target, ignore_errors=True)
        raise


def _fill(stage, target):
    for path in sorted(stage.rglob("*")):
        rel = path.relative_to(stage)
        mode = os.lstat(path).st_mode
        if stat.S_ISDIR(mode):
            os.mkdir(target / rel, 0o700)
        elif stat.S_ISREG(mode):
            fd = os.open(target / rel, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
                shutil.copyfileobj(src, out)
        else:
            raise Refused("special file in snapshot")
    for path in sorted(target.rglob("*"), reverse=True):
        path.chmod(0o555 if path.is_dir() else 0o444)
    target.chmod(0o555)


def snapshot(figure, repo, remote="origin", gitea="https://gitea.home.arpa", slug="bill/anatomy-lab"):
    if not FIGURE_RE.fullmatch(figure):
        raise Refused("invalid figure")
    repo = Path(repo)
    git(repo, "fetch", "--quiet", remote, "main")
    main = f"{remote}/main"
    commit = git(repo, "log", "-1", "--first-parent", "--format=%H", main, "--", f"figures/{figure}")
    if not commit:
        raise Refused("no such figure on main")
    number, head = checked_head(gitea, slug, token(gitea), commit)
    if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{head}^{{commit}}"], capture_output=True).returncode:
        git(repo, "fetch", "--quiet", remote, f"refs/pull/{number}/head")
    if git(repo, "rev-parse", f"{main}:figures/{figure}") != git(repo, "rev-parse", f"{head}:figures/{figure}"):
        raise Refused("figure changed since its checked PR")
    parent = repo / "approved" / figure
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=parent, prefix=".stage-"))
    try:
        archive = tempfile.TemporaryFile()
        archive.write(git(repo, "archive", "--format=tar", main, f"figures/{figure}", data=True))
        archive.seek(0)
        extract(archive, figure, stage)
        sha12 = manifest(stage)[:12]
        seal(stage, parent / sha12)
        return sha12
    finally:
        shutil.rmtree(stage, ignore_errors=True)
