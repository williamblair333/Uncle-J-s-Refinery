#!/bin/bash
set +x
set -eu -o pipefail
ulimit -c 0
umask 077
# A fixed PATH and no loader/startup hooks (q131, same as ~/qfx3): Debian puts ~/.local/bin first, where an agent
# running as bill could drop a fake binary. DISPLAY, WAYLAND_DISPLAY, DBUS_SESSION_BUS_ADDRESS and XDG_RUNTIME_DIR stay:
# the browser sign-in needs them. python3 -I ignores every PYTHON* variable anyway.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT BASH_ENV ENV PYTHONPATH PYTHONSTARTUP PYTHONHOME
[[ $(/usr/bin/id -un) == bill ]] || exit 1
log=/home/bill/.local/state/quality-framework/william-run.log
mkdir -p "${log%/*}"
exec > >(tee -a "$log") 2>&1
echo "=== START QFBG $(date -Is) $*"
reason=failed
trap 'rc=$?; echo "=== DONE QFBG rc=$rc ($reason) $(date -Is)"' EXIT
# --head is required: the merge must be pinned to the head William approved.
(( $# == 4 )) && [[ $3 == --head && $4 =~ ^[0-9a-f]{40}$ ]] || exit 2
[[ $1 =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $2 =~ ^[1-9][0-9]*$ ]] || exit 2
for part in "${1%%/*}" "${1#*/}"; do [[ $part != . && $part != .. ]] || exit 2; done
/usr/bin/python3 -I -S -c '
import hashlib, pathlib, subprocess, sys
root = pathlib.Path("@ROOT@")
git_env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}
git_base = ["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
top = subprocess.run(git_base + ["rev-parse", "--show-toplevel"], env=git_env, capture_output=True, text=True)
if top.returncode != 0 or pathlib.Path(top.stdout.strip()).resolve() != root.resolve():
    sys.exit("QFBG checkout mismatch: toplevel")
head = subprocess.run(git_base + ["rev-parse", "HEAD"], env=git_env, capture_output=True, text=True)
if head.returncode != 0 or head.stdout.strip() != "@HEAD@":
    sys.exit("QFBG checkout mismatch: HEAD")
ls_files = subprocess.run(git_base + ["ls-files", "-v"], env=git_env, capture_output=True, text=True)
if ls_files.returncode != 0:
    sys.exit("QFBG checkout mismatch: git ls-files failed")
flagged = [line[2:] for line in ls_files.stdout.splitlines() if len(line) > 2 and (line[0].islower() or line[0] == "S")]
if flagged:
    sys.exit("QFBG checkout mismatch: flagged " + ", ".join(flagged[:5]))
status = subprocess.run(git_base + ["status", "--porcelain", "--ignored", "--untracked-files=all"], env=git_env, capture_output=True, text=True)
if status.returncode != 0:
    sys.exit("QFBG checkout mismatch: git status failed")
if status.stdout:
    dirty = [line[3:] if len(line) > 3 else line for line in status.stdout.splitlines()[:5]]
    sys.exit("QFBG checkout mismatch: dirty " + ", ".join(dirty))
# Each pinned file is read ONCE here; qfbg compiles break_glass.py and qfmc.py from these verified bytes, never from disk.
pinned = {}
for line in """@MANIFEST@""".splitlines():
    expected, rel = line.split(" ", 1)
    fpath = root / rel
    data = fpath.read_bytes() if fpath.is_file() else b""
    if hashlib.sha256(data).hexdigest() != expected:
        sys.exit(f"QFBG checkout mismatch: {rel}")
    pinned[rel] = data
path = pathlib.Path("@SCRIPT@")
data = pinned.get(str(path.relative_to(root)), b"")
if hashlib.sha256(data).hexdigest() != "@SHA256@":
    sys.exit("QFBG hash mismatch")
sys.argv[0] = str(path)
exec(compile(data, str(path), "exec"), {"__name__": "__main__", "__file__": str(path), "PINNED": pinned})
' "$@"
reason=ok
