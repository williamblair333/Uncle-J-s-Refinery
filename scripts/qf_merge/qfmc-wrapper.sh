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
import hashlib, pathlib, sys
path = pathlib.Path("@SCRIPT@")
data = path.read_bytes()
if hashlib.sha256(data).hexdigest() != "@SHA256@":
    sys.exit("QFMC hash mismatch")
sys.argv[0] = str(path)
exec(compile(data, str(path), "exec"), {"__name__":"__main__", "__file__":str(path)})
' "$@"
reason=ok
