#!/bin/bash
set +x
set -eu -o pipefail
ulimit -c 0
umask 077
# A fixed PATH and no loader/startup hooks (review 12-19): Debian puts ~/.local/bin first, where an agent running as
# bill could drop a fake su or sudo that captures William's password. The Python side also uses absolute paths.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT BASH_ENV ENV PYTHONPATH PYTHONSTARTUP PYTHONHOME
[[ $(/usr/bin/id -un) == bill ]] || exit 1
log=/home/bill/.local/state/quality-framework/william-run.log
mkdir -p "${log%/*}"
exec > >(tee -a "$log") 2>&1
echo "=== START QFX3 $(date -Is) $*"
reason=failed
trap 'rc=$?; echo "=== DONE QFX3 rc=$rc ($reason) $(date -Is)"' EXIT
# One optional mode; anything else is refused before any code runs.
(( $# <= 1 )) || exit 2
[[ ${1:-apply} =~ ^(apply|check|revoke|undo)$ ]] || exit 2
/usr/bin/python3 -I -S -c '
import hashlib, pathlib, subprocess, sys
root = pathlib.Path("@ROOT@")
git_env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}
git_base = ["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
top = subprocess.run(git_base + ["rev-parse", "--show-toplevel"], env=git_env, capture_output=True, text=True)
if top.returncode != 0 or pathlib.Path(top.stdout.strip()).resolve() != root.resolve():
    sys.exit("QFX3 checkout mismatch: toplevel")
head = subprocess.run(git_base + ["rev-parse", "HEAD"], env=git_env, capture_output=True, text=True)
if head.returncode != 0 or head.stdout.strip() != "@HEAD@":
    sys.exit("QFX3 checkout mismatch: HEAD")
ls_files = subprocess.run(git_base + ["ls-files", "-v"], env=git_env, capture_output=True, text=True)
if ls_files.returncode != 0:
    sys.exit("QFX3 checkout mismatch: git ls-files failed")
flagged = [line[2:] for line in ls_files.stdout.splitlines() if len(line) > 2 and (line[0].islower() or line[0] == "S")]
if flagged:
    sys.exit("QFX3 checkout mismatch: flagged " + ", ".join(flagged[:5]))
status = subprocess.run(git_base + ["status", "--porcelain", "--ignored", "--untracked-files=all"], env=git_env, capture_output=True, text=True)
if status.returncode != 0:
    sys.exit("QFX3 checkout mismatch: git status failed")
if status.stdout:
    dirty = [line[3:] if len(line) > 3 else line for line in status.stdout.splitlines()[:5]]
    sys.exit("QFX3 checkout mismatch: dirty " + ", ".join(dirty))
# Each pinned file is read ONCE here; qfx3 compiles its modules from these verified bytes, never from disk.
pinned = {}
for line in """@MANIFEST@""".splitlines():
    expected, rel = line.split(" ", 1)
    fpath = root / rel
    data = fpath.read_bytes() if fpath.is_file() else b""
    if hashlib.sha256(data).hexdigest() != expected:
        sys.exit(f"QFX3 checkout mismatch: {rel}")
    pinned[rel] = data
path = pathlib.Path("@SCRIPT@")
data = pinned.get(str(path.relative_to(root)), b"")
if hashlib.sha256(data).hexdigest() != "@SHA256@":
    sys.exit("QFX3 hash mismatch")
sys.argv[0] = str(path)
exec(compile(data, str(path), "exec"), {"__name__": "__main__", "__file__": str(path), "PINNED": pinned})
' "$@"
reason=ok
