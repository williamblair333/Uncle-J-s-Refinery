#!/usr/bin/env bash
# Tell the merge bot which security keys may approve, and how to message William. See docs/regent.md, Install.
#   bash scripts/regent/install-bot.sh a b     the key entries to accept, made with enroll.sh
#   bash scripts/regent/install-bot.sh --undo  switch approvals by key off again
# It asks for a touch of every key first, then for the sudo password. It prints no credential.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
keys=${REGENT_KEYS:-$HOME/.config/regent}
bot=${REGENT_BOT_FOLDER:-/var/lib/ci-qfgate/merge}
user=${REGENT_BOT_USER:-ci-qfgate}
settings=${REGENT_SETTINGS:-$root/.env}
stop() { echo "STOP: $*. Nothing was installed."; exit 1; }

[[ $(id -u) != 0 ]] || stop "run this as yourself, without sudo; it asks for sudo when it needs it"
if [[ ${1:-} == --undo ]]; then
    sudo rm -f -- "$bot/regent.allowed_signers" "$bot/regent-telegram"
    echo "OK approvals by key are off. Approving in the browser works as before."
    exit 0
fi
[[ $# -gt 0 ]] || { echo "usage: install-bot.sh NAME... | --undo"; exit 2; }

value() {   # one setting; a later line wins, as in scripts/qf-alert.sh
    awk -v k="$1" '{ sub(/\r$/, ""); sub(/^[ \t]*export[ \t]+/, "") }
        index($0, k "=") == 1 { v = substr($0, length(k) + 2)
            if (v ~ /^".*"$/ || v ~ /^\047.*\047$/) v = substr(v, 2, length(v) - 2)
            last = v } END { if (last != "") print last }' "$settings"
}
[[ -r $settings ]] || stop "can't read the Telegram settings file (set REGENT_SETTINGS)"
credential=$(value TELEGRAM_BOT_TOKEN)
chat=$(value TELEGRAM_CHAT_ID)
[[ $credential =~ ^[0-9]+:[A-Za-z0-9_-]+$ && $chat =~ ^-?[0-9]+$ ]] || stop "the Telegram settings are missing or odd"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
: > "$work/list"
for name in "$@"; do
    [[ $name =~ ^[a-z]$ && -f $keys/$name && -f $keys/$name.pub ]] || stop "no key entry '$name' in $keys"
    grep -qxF "$name" "$work/done" 2>/dev/null && stop "key $name is named twice"
    echo "$name" >> "$work/done"
    echo
    print=$(ssh-keygen -l -f "$keys/$name.pub" | cut -d' ' -f2)
    echo "Key $name: $print"
    read -r -p "Plug in key $name (only that one), then press Enter. It will blink: touch it. " _
    mkdir "$work/$name"
    install -m 0600 -- "$keys/$name" "$keys/$name.pub" "$work/$name/"
    REGENT_KEYS="$work/$name" python3 "$here/sign.py" bill/key-check 1 "$(printf 'a%.0s' {1..40})" \
        --no-checkout --out "$work/$name/comment" || stop "key $name didn't sign"
    read -r kind blob _ < "$work/$name/$name.pub"
    echo "william namespaces=\"qf-approve\" $kind $blob" >> "$work/list"
done
python3 -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import regent; regent.check_signers(open(sys.argv[2]).read())' \
    "$root/scripts/qf_merge" "$work/list" || stop "the list of keys isn't right"

echo
echo "Every key answered. Now the sudo password, to install the list for the merge bot."
sudo test -f "$bot/regent.py" || stop "the merge bot in $bot has no regent.py yet: update it first (bash ~/qfmc)"
printf '%s %s\n' "$credential" "$chat" | sudo install -o "$user" -g "$user" -m 0600 /dev/stdin "$bot/regent-telegram"
# Last, because this file is what switches it on.
sudo install -o root -g root -m 0644 /dev/stdin "$bot/regent.allowed_signers" < "$work/list"
if ! sudo cat "$bot/regent.allowed_signers" | cmp -s - "$work/list"; then
    sudo rm -f -- "$bot/regent.allowed_signers"
    echo "FAILED: the installed list differs from the checked one. It was taken out again, so approvals by key are off."
    exit 1
fi
if sudo test -e "$bot/regent.off"; then
    echo "The keys are installed for: $*. But approvals by key are PAUSED, because this file is there: $bot/regent.off"
    echo "To end the pause: sudo rm $bot/regent.off"
    exit 0
fi
echo "OK approvals by key are on for: $*. To switch them off: bash $here/install-bot.sh --undo"
