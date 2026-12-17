#!/bin/bash
set +x
set -eu -o pipefail
ulimit -c 0
umask 077
[[ $(id -un) == bill ]] || exit 1
log=/home/bill/.local/state/quality-framework/william-run.log
mkdir -p "${log%/*}"
exec > >(tee -a "$log") 2>&1
echo "=== START QFMC $(date -Is)"
reason=failed
trap 'rc=$?; echo "=== DONE QFMC rc=$rc ($reason) $(date -Is)"' EXIT
case "${1-apply}" in apply|check|rollback) ;; *) exit 2 ;; esac
(( $# <= 1 )) || exit 2
/usr/bin/python3 -I -S -c '
import hashlib, pathlib, subprocess, sys
root = pathlib.Path("@ROOT@")
git_env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}
git_base = ["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
head = subprocess.run(git_base + ["rev-parse", "HEAD"], env=git_env, capture_output=True, text=True)
if head.returncode != 0 or head.stdout.strip() != "@HEAD@":
    sys.exit("QFMC checkout mismatch: HEAD")
status = subprocess.run(git_base + ["status", "--porcelain", "--ignored", "--untracked-files=all"], env=git_env, capture_output=True, text=True)
if status.returncode != 0:
    sys.exit("QFMC checkout mismatch: git status failed")
if status.stdout:
    dirty = [line[3:] if len(line) > 3 else line for line in status.stdout.splitlines()[:5]]
    sys.exit("QFMC checkout mismatch: dirty " + ", ".join(dirty))
for line in """@MANIFEST@""".splitlines():
    expected, rel = line.split(" ", 1)
    fpath = root / rel
    if not fpath.is_file() or hashlib.sha256(fpath.read_bytes()).hexdigest() != expected:
        sys.exit(f"QFMC checkout mismatch: {rel}")
path = pathlib.Path("@SCRIPT@")
data = path.read_bytes()
if hashlib.sha256(data).hexdigest() != "@SHA256@":
    sys.exit("QFMC hash mismatch")
sys.argv[0] = str(path)
exec(compile(data, str(path), "exec"), {"__name__":"__main__", "__file__":str(path)})
' "$@"
reason=ok
