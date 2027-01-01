#!/bin/bash
# Install the approval desk (desk.py) as a service of the user who runs this: agent on dma64. See docs/regent.md, The desk.
#   bash scripts/regent/install-desk.sh REPO NUMBER   install or update, then try it on an open pull request
#   bash scripts/regent/install-desk.sh --undo        stop it and remove what this script made
set -euo pipefail
umask 077
if [[ $* != --undo ]] && { (( $# != 2 )) || [[ ! $1 =~ ^bill/[A-Za-z0-9_.-]+$ || ! $2 =~ ^[1-9][0-9]*$ ]]; }; then
    sed -n '2,4s/^# *//p' "$0"
    exit 2
fi
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}    # some shells of agent have none
home=$(systemctl --user show-environment 2>/dev/null | sed -n 's/^HOME=//p') || true
export HOME=${home:-$HOME}      # where systemd looks for the unit; a session of agent can have another HOME
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
lib=$HOME/.local/lib/regent-desk
unit=$HOME/.config/systemd/user/regent-desk.service
in=${REGENT_DESK_IN:-/srv/qf-mail/to-agent}
out=${REGENT_DESK_OUT:-/srv/agent-outbox/desk}
path=/usr/local/bin:/usr/bin:/bin    # for the trial and the service alike
files=(scripts/regent/desk.py scripts/qf_merge/regent.py scripts/qf_merge/qf_merge.py scripts/gitea_pr.py)

undo() {
    systemctl --user disable --now regent-desk.service 2>/dev/null || true
    rm -f "$unit"
    systemctl --user daemon-reload || true
    for file in "${files[@]}"; do rm -f "$lib/${file##*/}"; done
    rm -f "$lib/gitconfig" "$out/alive" "$out/.lock" "$out"/*.json "$out"/.*.tmp
    for folder in "$lib" "$out"; do [[ ! -d $folder ]] || rmdir "$folder" || echo "Left $folder: it isn't empty."; done
}

if [[ $1 == --undo ]]; then
    undo
    echo "The desk is removed. Approving on the web page keeps working."
    exit 0
fi
[[ -O $(dirname "$out") ]] || {
    echo "STOP: run it as the owner of $(dirname "$out"), whose Gitea login the desk uses, not as $(id -un)."; exit 1; }
[[ -w $in ]] || { echo "STOP: $(id -un) can't write in $in, so it can't pick up requests."; exit 1; }
[[ $(loginctl show-user "$(id -un)" -p Linger --value) == yes ]] || {
    echo "STOP: the desk would stop when $(id -un) logs out. Run this once, then again: loginctl enable-linger"; exit 1; }

# The login may be set in this checkout only. The desk gets a copy of that setting for itself, so agent's other folders
# don't change. The trial runs as the service will: in the home folder, with nothing else from this shell.
kept=$(mktemp -d)
trap 'rm -rf "$kept"' EXIT
login=$kept/login
: > "$login"
while IFS= read -r -d '' entry; do
    [[ $entry == *$'\n'* ]] || entry+=$'\ntrue'
    rm -f "$kept/one"   # one at a time: git would sort them into the sections it has, and their order counts
    git config --file "$kept/one" --add -- "${entry%%$'\n'*}" "${entry#*$'\n'}"
    cat "$kept/one" >> "$login"
done < <(git -C "$root" config -z --get-regexp '^credential\.')

echo "Trying the login on $1 #$2, before anything is installed"
trial() {
    env -i -C "$HOME" HOME="$HOME" PATH="$path" GIT_CONFIG_GLOBAL="$login" REGENT_DESK_IN="$in" \
        ${GITEA_URL:+GITEA_URL="$GITEA_URL"} /usr/bin/python3 - "$1/desk.py" "$2" "$3" <<'EOF'
import importlib.util, os, sys
os.environ["GIT_TERMINAL_PROMPT"] = "0"
spec = importlib.util.spec_from_file_location("desk", sys.argv[1])
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)
try:
    seen = desk.answer({"do": "show", "repo": sys.argv[2], "pr": int(sys.argv[3])})
except desk.cli.GiteaAPIError:
    sys.exit("STOP: this checkout's git settings (credential.*) give no Gitea login that works from the home folder.")
except Exception as why:
    sys.exit(f"STOP: {why if isinstance(why, desk.Refused) else type(why).__name__}")
print(f"  read it: commit {seen['head'][:12]}, {len(seen['files'])} files, tier {seen['tier']}")
EOF
}
trial "$root/scripts/regent" "$1" "$2"

# From here on, a failure puts back what was there: the working desk of before, or nothing.
had=
if [[ -f $unit && -f $lib/desk.py && -f $lib/gitconfig ]]; then
    had=1
    cp -p "$lib"/*.py "$lib/gitconfig" "$unit" "$kept/"
fi
back() {
    trap - ERR
    set +e      # each step of the way back counts, also after one that fails
    if [[ $had ]]; then
        echo "STOP: it didn't work. The desk of before is put back."
        cp -p "$kept"/*.py "$kept/gitconfig" "$lib/"
        cp -p "$kept/${unit##*/}" "$unit"
        systemctl --user daemon-reload || true
        systemctl --user restart regent-desk.service || true
    else
        echo "STOP: it didn't work, so the desk is taken out again."
        undo
    fi
    exit 1
}
trap back ERR
mkdir -p "$lib" "${unit%/*}"
for file in "${files[@]}"; do install -m 600 "$root/$file" "$lib/${file##*/}"; done
install -m 600 "$login" "$lib/gitconfig"
cat > "$unit" <<EOF
[Unit]
Description=Approval desk: shows pull requests to just approve and posts signed approvals

[Service]
UnsetEnvironment=GITEA_TOKEN GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
Environment="PATH=$path" "REGENT_DESK_IN=$in" "REGENT_DESK_OUT=$out" "GIT_CONFIG_GLOBAL=$lib/gitconfig"${GITEA_URL:+ "GITEA_URL=$GITEA_URL"}
ExecStart=/usr/bin/python3 "$lib/desk.py"
Restart=always
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable regent-desk.service
systemctl --user restart regent-desk.service
rm -f "$out/alive"   # the old desk wrote it until it stopped; only the new one may answer for itself
want=$(sha256sum "$lib/desk.py" | cut -c1-12)
for _ in {1..20}; do
    if [[ -n $(find "$out/alive" -newer "$unit" 2>/dev/null) && $(<"$out/alive") == "$want" ]]; then
        [[ $(stat -c %g "$out/alive") == $(stat -c %g "$(dirname "$out")") ]] || {
            echo "The desk's answers have the wrong group, so just approve can't read them."; back; }
        echo "The desk is open (version $want). Its log: journalctl --user -u regent-desk"
        exit 0
    fi
    sleep 0.5
done
echo "The desk didn't start. Its last lines:"
journalctl --user -u regent-desk -n 10 --no-pager || true
back
