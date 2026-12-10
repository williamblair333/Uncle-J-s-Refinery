"""File handoff for authorized Telegram /work requests."""

import datetime
import fcntl
import json
import os
import re
import runpy
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

if __name__ != "__main__":
    import tg_security as security

JOB_ID = r"work-[0-9]{8}T[0-9]{6}-" r"[0-9a-f]{16}"
JOB_NAME = re.compile(JOB_ID + r"\.json")
JOB_KEYS = {"id", "ts", "chat_id", "message_id", "prompt"}
MAX_BYTES = 8 * 1024
KEEP = 50
OUTPUT_LIMIT = 64 * 1024
CLAUDE_ENV = {
    "HOME", "USER", "LOGNAME", "PATH", "SHELL", "TERM", "LANG", "TZ",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "CLAUDE_CONFIG_DIR",
}
INSTALL_ROOT = Path(__file__).resolve().parents[2]
SECURITY_PATH = Path("scripts/lib/tg_security.py")


@contextmanager
def spool_dir(path, *, parent=None):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if parent is None:
        parts = Path(path).parts
        if not os.path.isabs(path) or ".." in parts:
            raise ValueError("spool directory must be absolute")
        fd = os.open(parts[0], flags)
    else:
        fd = os.open(path, flags, dir_fd=parent)
    try:
        if parent is None:
            for component in parts[1:]:
                child = os.open(component, flags, dir_fd=fd)
                os.close(fd)
                fd = child
        details = os.fstat(fd)
        if details.st_mode & stat.S_IWOTH:
            raise ValueError("spool directory is world-writable")
        if parent is not None:
            if details.st_dev != os.fstat(parent).st_dev:
                raise ValueError("spool subdirectories must be on the same filesystem")
            if details.st_uid != os.geteuid() or details.st_mode & stat.S_IWGRP:
                raise ValueError("spool subdirectories must be owned by the drainer")
        yield fd
    finally:
        os.close(fd)


def enqueue(path, chat_id, message_id, prompt):
    prompt, error = security.sanitize_input(prompt)
    if error:
        raise ValueError(error)
    if "\0" in prompt or type(message_id) is not int:
        raise ValueError("invalid message for the work spool")
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    job_id = f"work-{stamp}-{secrets.token_hex(8)}"
    timestamp = now.isoformat(timespec="seconds")
    job = dict(id=job_id, ts=timestamp, chat_id=int(chat_id),
               message_id=message_id, prompt=prompt)
    payload = json.dumps(job, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("encoded job exceeds the spool size limit")

    with spool_dir(path) as directory:
        if os.fstat(directory).st_uid != os.geteuid():
            raise ValueError("spool directory must be owned by the writer")
        temp = f".{job_id}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(temp, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fchmod(stream.fileno(), 0o640)
                os.fsync(stream.fileno())
            os.replace(temp, job_id + ".json", src_dir_fd=directory,
                       dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temp, dir_fd=directory)
            except FileNotFoundError:
                pass
    return job_id


def writer_uid():
    import pwd

    override = os.environ.get("WORK_SPOOL_WRITER_UID")
    if override is not None:
        if not re.fullmatch(r"[0-9]+", override):
            raise ValueError("WORK_SPOOL_WRITER_UID must be a numeric UID")
        return int(override)
    try:
        return pwd.getpwnam("uj-notify").pw_uid
    except KeyError:
        raise ValueError("cannot resolve the uj-notify writer UID") from None


def validate_install(root, clone):
    if root.is_relative_to(clone) or Path(__file__).resolve().is_relative_to(clone):
        raise ValueError("drainer install must be outside AGENT_WORK_CLONE")
    libraries = root / "lib"
    files = [
        root / "scripts" / "work-spool-drain.sh",
        root / "scripts" / "lib" / "work_spool.py",
        root / SECURITY_PATH,
        libraries / "notify.sh",
        libraries / "notify-telegram.sh",
        *libraries.glob("notify*.sh"),
    ]
    checked = set()
    for file in files:
        resolved = file.resolve(strict=True)
        if resolved != file or resolved.is_relative_to(clone):
            raise ValueError(f"unsafe drainer install path: {file}")
        for path in (resolved, *resolved.parents):
            if path not in checked:
                if path.stat().st_uid == os.geteuid() or os.access(path, os.W_OK):
                    raise ValueError(f"drainer install is writable by the current user: {path}")
                checked.add(path)


def execution_settings():
    path = Path(os.environ.get("AGENT_WORK_CLONE", ""))
    if not path.is_absolute():
        raise ValueError("AGENT_WORK_CLONE must be absolute")
    clone = path.resolve(strict=True)
    project = Path(os.environ["PROJ_ROOT"])
    if not project.is_absolute():
        raise ValueError("PROJ_ROOT must be absolute")
    project = project.resolve(strict=True)
    if clone.is_relative_to(project) or project.is_relative_to(clone):
        raise ValueError("AGENT_WORK_CLONE must be outside PROJ_ROOT")
    override = os.environ.get("WORK_SPOOL_INSTALL_ROOT")
    if override is not None:
        validate_install(Path(override).resolve(strict=True), clone)
    validate_install(INSTALL_ROOT, clone)
    git_dir = clone / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        raise ValueError("AGENT_WORK_CLONE must have its own .git directory")
    env = {
        key: value for key, value in os.environ.items()
        if key in CLAUDE_ENV or key.startswith("LC_")
    }
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=clone, env=env,
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode or Path(result.stdout.rstrip("\n")) != clone:
        raise ValueError("AGENT_WORK_CLONE must be a Git checkout root")
    timeout = int(os.environ.get("WORK_SPOOL_TIMEOUT", "1800"))
    if timeout <= 0:
        raise ValueError("WORK_SPOOL_TIMEOUT must be positive")
    max_age = int(os.environ.get("WORK_SPOOL_MAX_AGE", "3600"))
    if max_age <= 0:
        raise ValueError("WORK_SPOOL_MAX_AGE must be positive")
    return clone, env, timeout, max_age


def check_file(details, uid):
    if details.st_uid != uid:
        raise PermissionError("unexpected writer UID")
    if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
        raise ValueError("job must be a regular file with one link")
    if details.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise ValueError("job must be writable only by its owner")
    if details.st_size > MAX_BYTES:
        raise ValueError("job exceeds the spool size limit")


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def read_job(directory, name, uid, original, max_age):
    claimed = os.stat(name, dir_fd=directory, follow_symlinks=False)
    check_file(claimed, uid)
    if not os.path.samestat(original, claimed):
        raise ValueError("job changed during claim")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        details = os.fstat(stream.fileno())
        check_file(details, uid)
        if not os.path.samestat(claimed, details):
            raise ValueError("job changed while opening")
        payload = stream.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("job exceeds the spool size limit")
    job = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(job, dict) or job.keys() != JOB_KEYS:
        raise ValueError("invalid job keys")
    if (job["id"] != name.removesuffix(".json") or type(job["chat_id"]) is not int
            or type(job["message_id"]) is not int):
        raise ValueError("invalid job identifiers")
    if not isinstance(job["ts"], str) or not isinstance(job["prompt"], str):
        raise ValueError("invalid job field type")
    try:
        timestamp = datetime.datetime.fromisoformat(job["ts"])
    except ValueError:
        raise ValueError("invalid job timestamp") from None
    if (timestamp.utcoffset() != datetime.timedelta(0)
            or timestamp.strftime("%Y%m%dT%H%M%S") != name.split("-")[1]):
        raise ValueError("invalid job timestamp")
    age = datetime.datetime.now(datetime.timezone.utc) - timestamp
    if not 0 <= age.total_seconds() <= max_age:
        raise ValueError("job timestamp is outside the allowed age")
    prompt, error = security.sanitize_input(job["prompt"])
    if error or prompt != job["prompt"] or "\0" in prompt:
        raise ValueError("invalid job prompt")
    prompt.encode("utf-8")  # Reject unpaired surrogates before building argv.
    return job


def run_job(job, clone, env, timeout):
    claude = os.environ.get("CLAUDE_BIN", "claude")
    argv = security.build_claude_argv(claude, "", "", job["prompt"])
    try:
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            with subprocess.Popen(
                ["timeout", "--foreground", "--kill-after=5s", str(timeout), *argv],
                cwd=clone, env=env, stdin=subprocess.DEVNULL,
                stdout=stdout, stderr=stderr, start_new_session=True,
            ) as process:
                try:
                    status = process.wait(timeout=timeout + 15)
                except subprocess.TimeoutExpired:
                    status = 124
                if status in (124, 137):
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    return False, f"⚠️ Claude timed out after {timeout} seconds."
                if status:
                    return False, "⚠️ Claude exited with an error."
                stdout.seek(0)
                response = stdout.read(OUTPUT_LIMIT).decode("utf-8", errors="replace")
    except OSError:
        return False, "⚠️ Claude could not start."
    return True, response.strip() or "⚠️ No response received. Please try again."


def notify(job, response):
    library = INSTALL_ROOT / "lib" / "notify.sh"
    scanned = security.scan_output(response.replace("\0", ""))
    message = security.escape_html_response(scanned)[:4096]
    if message.rfind("&") > message.rfind(";"):
        message = message[:message.rfind("&")]
    env = dict(os.environ, TELEGRAM_CHAT_ID=str(job["chat_id"]))
    env.pop("BASH_ENV", None)
    result = subprocess.run(
        ["bash", "-c", 'source "$1" && notify_send_text "$2"',
         "work-spool", str(library), message],
        env=env, cwd=INSTALL_ROOT, timeout=30,
    )
    return result.returncode == 0


def move(name, source, target):
    os.replace(name, name, src_dir_fd=source, dst_dir_fd=target)


def prune(directory):
    entries = []
    for name in os.listdir(directory):
        if JOB_NAME.fullmatch(name):
            details = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISDIR(details.st_mode):
                entries.append((details.st_ctime_ns, name))
    for _, name in sorted(entries, reverse=True)[KEEP:]:
        os.unlink(name, dir_fd=directory)


def drain(path):
    uid = writer_uid()
    settings = execution_settings()
    if __name__ == "__main__":
        global security
        exports = runpy.run_path(str(INSTALL_ROOT / SECURITY_PATH))
        security = SimpleNamespace(**exports)

    with ExitStack() as stack:
        root = stack.enter_context(spool_dir(path))
        if os.fstat(root).st_uid != uid:
            raise ValueError("spool directory must be owned by the writer")

        folders = {}
        for name in ("processing", "done", "failed", "seen"):
            try:
                os.mkdir(name, 0o700, dir_fd=root)
            except FileExistsError:
                pass
            folders[name] = stack.enter_context(spool_dir(name, parent=root))

        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        lock = os.open("drain.lock", flags, 0o600, dir_fd=folders["processing"])
        stack.callback(os.close, lock)
        lock_info = os.fstat(lock)
        check_file(lock_info, os.geteuid())
        if stat.S_IMODE(lock_info.st_mode) != 0o600:
            raise ValueError("spool lock must have mode 0600")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return

        for name in sorted(os.listdir(root)):
            if not JOB_NAME.fullmatch(name):
                if name.startswith("work-"):
                    print("work spool: ignoring invalid job filename", file=sys.stderr)
                continue
            try:
                details = os.stat(name, dir_fd=root, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if details.st_uid != uid or stat.S_ISDIR(details.st_mode):
                print(f"work spool: leaving refused entry {name}", file=sys.stderr)
                continue
            if process_one(name, details, uid, root, folders, settings):
                break
        for folder in ("done", "failed"):
            prune(folders[folder])


def process_one(name, details, uid, root, folders, settings):
    processing = folders["processing"]
    # Avoid overwriting a prior claim after an interrupted drain.
    try:
        os.stat(name, dir_fd=processing, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        print(f"work spool: job already exists in processing: {name}", file=sys.stderr)
        return False

    destination = "failed"
    try:
        move(name, root, processing)
    except FileNotFoundError:
        return False
    clone, env, timeout, max_age = settings
    receipt = {"id": name.removesuffix(".json"), "status": "refused"}
    try:
        job = read_job(processing, name, uid, details, max_age)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            marker = os.open(job["id"], flags, 0o600, dir_fd=folders["seen"])
        except FileExistsError:
            raise ValueError("job ID already seen") from None
        os.close(marker)
        os.fsync(folders["seen"])
    except (OSError, ValueError, RecursionError) as error:
        print(f"work spool: refused {name} ({error})", file=sys.stderr)
        job = None

    os.unlink(name, dir_fd=processing)
    if job is not None:
        receipt = job
        success, response = run_job(job, clone, env, timeout)
        try:
            sent = notify(job, response)
        except (OSError, subprocess.TimeoutExpired):
            sent = False
        if not sent:
            print(f"work spool: notification failed for {name}", file=sys.stderr)
        if success and sent:
            destination = "done"

    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, 0o600, dir_fd=processing)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(receipt, stream, ensure_ascii=False)
        move(name, processing, folders[destination])
    except OSError as error:
        print(f"work spool: could not archive {name} ({error})", file=sys.stderr)
    return True


if __name__ == "__main__":
    try:
        path = os.environ.get("TG_WORK_SPOOL_DIR")
        if path is not None:
            drain(path)
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f"work spool: {error}")
