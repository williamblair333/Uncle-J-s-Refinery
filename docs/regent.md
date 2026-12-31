# Approving a pull request with a touch

In a few critical repos the merge bot waits for William's approval. Until now that meant opening the pull request in a
browser. With regent mode he says "approved" to the session that showed him the PR and touches his security key.

**It is off until the last Install step below is done.** Approving in the browser always works.

## Without a session: `just approve`

In a terminal, in the Refinery's folder:

```bash
just approve autark 260
```

It works for a pull request from anyone. It shows the title, the author, the checks, the text and the files, and then your key
blinks. **The touch is the yes**: there is nothing to type. To stop, press Ctrl-C or don't touch the key for a minute, and
nothing is approved. After the touch the approval is posted, the merge bot sends you a Telegram message that names the pull
request, and merges it.

To read the whole change first, add `--diff` (or `-d`). It opens in a reader; press `q` to leave it, and then your key blinks:

```bash
just approve autark 260 --diff
```

It says so, and doesn't ask for a touch, when a touch can't get the pull request merged: it's closed, on hold, has
conflicts, comes from a fork, or changes protected files. For protected files it prints the other command to use.

## All of them at once: `just approvals`

1. List every pull request that waits for you, in all projects:

   ```bash
   just approvals
   ```

   Each has a number, its title, what it's for, its checks and a link. Read them on their pages.
2. Approve all of them with one touch:

   ```bash
   just approvals --touch
   ```

   To leave some out, give their numbers: `just approvals --touch --skip 2,3`.

It approves only what your last list showed, at the commit you saw. A pull request that is new or changed since then is
left out, and it says so. List again to get those. You get one Telegram message for each, and the merge bot merges one
per project at a time.

The list also names what a touch can't do: pull requests that change protected files, with the command for each, those
with failing or unfinished checks, and those you have approved already. One touch takes 20 at most and is good for two
hours.

### The desk

`just approve` has no Gitea login. A small helper, `scripts/regent/desk.py`, runs as a service of the user `agent`, who
has one. It can do three things: name the open pull requests, show one, and post a text that is one signed approval of its current commit. It
can't merge, push, or approve in its own name.

Its log is `journalctl --user -u regent-desk`, as `agent`. Any program that runs as `bill` can ask the desk to show a pull
request. It can't approve one without the touch.

### Runbook

For `just approve` and the desk (`scripts/regent/desk.py`). The keys themselves are in the Runbook further down.

- **Get inputs:** the user `agent` with a checkout of the Refinery in which `git credential fill` finds its Gitea login, and
  the two folders it shares with `bill`: `/srv/qf-mail/to-agent` and `/srv/agent-outbox`.
- **Install:** as `agent`, in a checkout of the Refinery, with any open pull request to try it on:
  `bash scripts/regent/install-desk.sh bill/autark 260`. It stops when the login doesn't work. It copies the
  checkout's `credential.*` git settings to `~/.local/lib/regent-desk/gitconfig`, which only the desk uses. Run it again
  after a change of the desk's files or of those settings.
- **Update for `just approvals`:** first the merge bot (`scripts/qf_merge/README.md`), which must know lists, then the desk (Install,
  above). Until the desk is new, `just approvals` says that it's older and asks for no touch.
- **Configure:** `REGENT_LIST` (`~/.local/state/regent/list.json`) is where `just approvals` keeps your last list, and
  `QF_MERGE_REPOS` (`config/qf-drift-repos.txt`) names the projects it looks at. `REGENT_DESK_IN` and `REGENT_DESK_OUT` are the two folders, for the installer and for `just approve`.
  `REGENT_DESK_SECONDS` (60) is how long `just approve` waits for the desk. `GITEA_URL` is the server.
- **Verify:** `just approve --check` says if the keys and the desk are there. `just approve autark 260 --dry-run` shows the
  pull request and approves nothing. `just approvals` approves nothing, and
  `just approvals --touch --dry-run` shows what a touch would approve. By hand:
  `python3 scripts/regent/approve.py --check` and `python3 scripts/regent/approvals.py`.
- **Undo:** as `agent`, `bash scripts/regent/install-desk.sh --undo`.

## What happens

1. The session shows the PR: what it does, the link and the first 12 characters of its commit.
2. William says "approved" in that session.
3. The session runs `scripts/regent/sign.py REPO N COMMIT --checkout FOLDER --out FILE`, where FOLDER is a local clone
   with that commit. The key blinks for 30 seconds at most, or as long as `REGENT_TOUCH_SECONDS` says.
4. He touches it. Not touching it is always a safe "no".
5. The signed text goes on the PR as a review comment. Who posts it doesn't matter: the signature is the proof.
6. The merge bot sends him a Telegram message naming the PR, waits two minutes, checks everything again and merges.

In a repo without CI it first waits until nobody has touched the PR for 15 minutes (`QUIET_MINUTES`). Posting the signed text
starts that wait again, and so does any later comment. The merge then comes about 20 minutes after the touch: write nothing on
the PR meanwhile, because the signature is good for one hour.

To stop it in those minutes, request changes on the PR.

An approval counts only for the PRs it names, each at one commit. A new push cancels it, and `sign.py` makes it last an hour. It doesn't work
for PRs that change protected files, because Gitea itself refuses to merge those without him. `sign.py` looks for them
in the clone and doesn't ask for a touch then.

## What the key can't do

The key has no screen. If a session shows him one PR and asks for a touch for another, the key can't tell. That is why the
merge bot sends its own message, with the PR it read from the signature. Read that message. If it names something else,
request changes at once, then switch the whole thing off (see Undo).

## Runbook

### Get inputs

- A security key that supports FIDO2, plugged in, and its PIN. A second key as a spare is a good idea.
- OpenSSH 8.9 or newer: `ssh -V`.

### Install

Start a clean shell first and type the commands below in it. Nothing another program left in your terminal, such as a
fake `sudo`, comes along. Leave it with `exit` when you're done.

```bash
/usr/bin/env -i HOME="$HOME" TERM="$TERM" PATH=/usr/sbin:/usr/bin:/sbin:/bin PYTHONNOUSERSITE=1 /bin/bash --noprofile --norc
```

With the first key plugged in:

```bash
bash scripts/regent/enroll.sh a
```

With the second key plugged in instead. Wait about 5 seconds after swapping:

```bash
bash scripts/regent/enroll.sh b
```

Each asks for the PIN once, then for a touch, and shows the key's fingerprint.

Then switch it on. This asks for a touch of each key, shows the same fingerprint, and then asks for the sudo password. The
merge bot itself must be up to date first (`bash ~/qfmc`, see `scripts/qf_merge/README.md`).

```bash
bash scripts/regent/install-bot.sh a b
```

It installs two files in the merge bot's folder, `/var/lib/ci-qfgate/merge`: the list of keys (`regent.allowed_signers`)
and the Telegram settings (`regent-telegram`).

The files in `~/.config/regent` are not secret. They are useless without the key itself.

### Configure

| Setting | Default | What it does |
| --- | --- | --- |
| `REGENT_KEYS` | `~/.config/regent` | the folder with the key entries |
| `REGENT_TOUCH_SECONDS` | `30` | how long it keeps asking for a touch; the key stops by itself after about 30 seconds and is then asked again |
| `REGENT_KEYGEN` | `/usr/bin/ssh-keygen` | the program that talks to the key |
| `REGENT_SETTINGS` | the stack's `.env` | the file with `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` |

By default the bot uses the same Telegram bot as the other alerts, so a hostile session could fake or delete its
message. A Telegram bot of its own, named in a separate settings file, closes that gap.

### Verify

This asks for a touch and changes nothing, because nobody posts the result:

```bash
python3 scripts/regent/sign.py bill/demo 1 "$(printf 'a%.0s' {1..40})" --no-checkout --out /tmp/regent-trial
```

It must end with `Signed with a.` or `Signed with b.` The script checks the signature with the merge bot's own code first.

### Undo

- **Stop all approvals by key now:** create the file `regent.off` in the merge bot's folder. Approving in the browser keeps
  working.

  ```bash
  sudo -u ci-qfgate touch /var/lib/ci-qfgate/merge/regent.off
  ```

- **A key is lost:** in a clean shell (see Install), run `bash scripts/regent/install-bot.sh` again with only the names of the keys you still have.
- **Remove it completely:** `bash scripts/regent/install-bot.sh --undo`, then delete `~/.config/regent`.

## When it doesn't work

| Message | Meaning |
| --- | --- |
| `device not found` | The key isn't plugged in, or this isn't the key the entry was made on. |
| `Key enrollment failed: invalid format` | Seen when Enter came while the keys were being swapped. Wait 5 seconds and run it again. A YubiKey with firmware below 5.2.3 can't make this kind of entry. |
| `it changes protected files` | A touch can't merge this one. Approve it in the browser and run the `~/qfbg` command the session gives you. |
| `no touch in time` | Nobody touched the key. Say "approved" again to retry. OpenSSH's own words for it, `incorrect passphrase supplied`, may follow; they aren't about a passphrase here. |
| `the key wants its PIN` | The key refused at once. See if it's set to ask for the PIN every time: `ykman fido info`, "Always Require UV". |
| `another approval is waiting for a touch` | Two sessions asked at once. Finish the first one. |
| `The desk that reads and posts for you isn't running` | As `agent`: `systemctl --user status regent-desk`. After a reboot it starts by itself. |
| `The desk didn't answer in time, so it isn't known` | Look at the pull request's page: a comment that starts with `regent-approve v1` means it was posted. |
| `There is no list to approve` | Run `just approvals` first. A list that a session made doesn't count. |
| `The desk is older than this command` | Install the desk again (The desk, Runbook, Install). |
| `the bot would refuse this signature` | The entry was made for another use. Make a new one with `enroll.sh`. |

If a signed PR doesn't merge, the bot's reason is in `/var/lib/ci-qfgate/merge/merge.log`.
