"""Publish a staged snapshot of an approved figure to the local handoff."""
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

if __package__:
    from . import client
else:
    import client


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def copy_files(source, dest):
    for name in os.listdir(source):
        path = dest / name
        mode = os.stat(name, dir_fd=source, follow_symlinks=False).st_mode
        if stat.S_ISDIR(mode):
            path.mkdir(mode=0o700)
            with directory(name, source) as child:
                copy_files(child, path)
        elif stat.S_ISREG(mode):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source)
            with os.fdopen(fd, "rb") as src, path.open("xb") as out:
                shutil.copyfileobj(src, out)
        else:
            raise ValueError("symlink or special file in approved copy")


def stage_copy(args, stage):
    # Pin each source directory so a replacement symlink cannot redirect a read.
    with ExitStack() as stack:
        source = None
        try:
            for part in (*args.repo.parts, "approved", args.figure, args.sha12):
                source = stack.enter_context(directory(part, source))
        except (FileNotFoundError, NotADirectoryError):
            raise ValueError("no approved copy") from None
        copy_files(source, stage)

    lines = []
    for path in stage.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            lines.append(f"{path.relative_to(stage)}\0{digest}\n")
    if not lines:
        raise ValueError("no approved copy")
    item = hashlib.sha256("".join(sorted(lines)).encode()).hexdigest()
    if item[:12] != args.sha12:
        raise ValueError("approved copy changed")
    return item


def prepare_target(target):
    for parent in (target.parent.parent, target.parent):
        parent.mkdir(mode=0o700, exist_ok=True)
        if parent.is_symlink():
            raise ValueError("symlink in handoff")


def publish(stage, target):
    for path in stage.rglob("*"):
        path.chmod(0o555 if path.is_dir() else 0o444)
    stage.chmod(0o555)
    if os.path.lexists(target):
        raise ValueError("target exists")
    os.rename(stage, target)


def send(args):
    source = args.repo / "approved" / args.figure / args.sha12
    if args.handoff.resolve().is_relative_to(source.resolve()):
        raise ValueError("handoff inside approved copy")
    args.handoff.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=args.handoff, prefix=".stage-"))
    try:
        item = stage_copy(args, stage)
        reply = client.request(dict(
            action="send", figure=args.figure, invention=client.invention(args.repo, args.figure),
            dest=args.dest, cost_usd=0, item_sha256=item, wrapper="qf-send/1",
        ), args.socket)
        client.anchor_if_present(reply)
        if not client.approved(reply):
            raise ValueError(client.failure(reply))
        target = args.handoff / args.dest / args.figure / args.sha12
        prepare_target(target)
        # Linux needs write access to update ".." on a cross-parent move.
        # Finish with a same-parent rename after sealing the directory.
        sibling = target.parent / stage.name
        if os.path.lexists(sibling):
            raise ValueError("staging name in use")
        os.rename(stage, sibling)
        stage = sibling
        publish(stage, target)
        stage = None
        print("approved", reply.get("code", args.sha12), target)
    finally:
        if stage is not None:
            # Undo read-only directory modes if publication failed after chmod.
            stage.chmod(0o700)
            for path in stage.rglob("*"):
                if path.is_dir():
                    path.chmod(0o700)
            shutil.rmtree(stage)


def main(argv=None):
    parser = client.parser("qf-send")
    parser.add_argument("sha12", metavar="SHA12")
    parser.add_argument("dest", metavar="DEST", choices=("patentengine", "attorney"))
    parser.add_argument("--handoff", type=Path, default=Path.home() / "qf-handoff")
    args = parser.parse_args(argv)
    if not re.fullmatch("[0-9a-f]{12}", args.sha12):
        parser.error("invalid SHA12")
    try:
        send(args)
    except (OSError, ValueError, RecursionError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
