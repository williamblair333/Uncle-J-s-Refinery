#!/usr/bin/env bash
# Make one approval key entry on the security key that is plugged in now. See docs/regent.md, Install.
#   bash scripts/regent/enroll.sh NAME      NAME: a or b
# It asks for the key's PIN once and for a touch. It never replaces an existing entry.
set -euo pipefail
keys=${REGENT_KEYS:-$HOME/.config/regent}
name=${1:-}
[[ $name =~ ^[a-z]$ ]] || { echo "usage: enroll.sh NAME (one letter: a or b)"; exit 2; }
if [[ -e $keys/$name || -e $keys/$name.pub ]]; then
    echo "STOP: $keys/$name exists already. Nothing was changed."
    exit 1
fi
mkdir -p "$keys"
chmod 0700 "$keys"
echo "Making key entry $name. Type the PIN if asked, then touch the key when it blinks."
"${REGENT_KEYGEN:-/usr/bin/ssh-keygen}" -q -t ed25519-sk -O application=ssh:qf-approve \
    -N "" -C "regent-$name" -f "$keys/$name"
print=$(ssh-keygen -l -f "$keys/$name.pub" | cut -d' ' -f2)
echo "OK key $name is ready: $print"
echo "install-bot.sh shows the same code again. If it differs, stop."
