# How to free the PC for a game

`just game` frees the GPU memory, RAM and CPU that Uncle J's background services hold, so a
game gets the whole machine. `just game restore` puts them back. It runs
[freeplay](/opt/proj/freeplay), a separate tool; this page covers how it fits into Uncle J.
For freeplay itself (every command, flag and message), read its own docs:

- [Your first game session](/opt/proj/freeplay/docs/tutorial.md), a walk-through
- [How-to guides](/opt/proj/freeplay/docs/how-to.md), including rebuilding on a new machine
- [Reference](/opt/proj/freeplay/docs/reference.md)

On this machine the big win is Heretic, the local model: it holds about 9 GB of the 12 GB
graphics card and about 10 GB of RAM.

## Set it up

Do this once per machine. Commands run from `/opt/proj` unless a step says otherwise.

1. Get freeplay and install it for your user:

   ```sh
   git clone http://10.0.0.100:3000/bill/freeplay.git
   cd freeplay && just install
   ```

   `just install` runs `pipx install --force .`, which installs a copy. After a `git pull`,
   run `just install` again to update it. You need Python 3.11 or newer and `pipx`
   (`sudo apt install pipx`, then `pipx ensurepath` and open a new terminal).

2. Tell freeplay what to leave running. Create `~/.config/freeplay/config.toml`. On a new PC,
   list what must stay up there: anything other machines use (here, Gitea and its CI runner)
   and anything that counts missed runs (here, Klarheit's timers). Everything not listed,
   Heretic included, starts ticked. This is the file on dma64:

   ```toml
   # gitea, gitea-runner: other hosts push and run CI here; stopping the runner kills a job.
   # portainer: tiny.  klarheit-*: Klarheit counts every missed slot as lost.
   keep = ["gitea", "gitea-runner", "portainer*", "klarheit-*"]
   pause = ["qemu-system-x86_64"]
   power_profile = "performance"
   ```

   Names in `keep` start unticked. `pause` names processes freeplay may offer to pause.
   dma64 has no "performance" power profile, so freeplay says so and skips that item.

3. Check it from the Uncle J folder:

   ```sh
   cd /opt/proj/Uncle-J-s-Refinery
   just game plan
   ```

   You should see the GPU and RAM totals, a ticked line for `llama-heretic`, and the kept
   items unticked. `plan` changes nothing.

## Play

1. `just game`. A checklist opens. Space ticks or unticks a line, Enter stops the ticked ones,
   `q` cancels. Your choices are remembered for next time.
2. Play.
3. Close the game, then `just game restore`.

`just game status` shows what's stopped at any time.

## What waits while you play

While a session is open, three parts of Uncle J refuse to put load back on the GPU. They
check `freeplay active`, which succeeds only while a session is open.

| Part | What it would have done | What you see instead |
|---|---|---|
| `scripts/heretic.sh` (`just heretic up`, ask_local, `just local-claude`, `just gpu`) | Start Heretic | `heretic: a game session is open (freeplay status); not starting Heretic.` |
| `scripts/comfy.sh` (`make_image`, the chat page's `/image`) | Start ComfyUI | `comfy: a game session is open (freeplay status); not starting ComfyUI.` |
| `scripts/render_gpu.py` restore after an image job | Restart Heretic after a render | `render_gpu: a game session is open; leaving Heretic parked` |

The healthcheck also changes its advice. Instead of telling you to start Heretic, it warns
`llama-heretic stopped for a game session (freeplay status); when done: just game restore`.

To start one of these anyway during a session, put `FREEPLAY_IGNORE=1` in front of the
command, for example `FREEPLAY_IGNORE=1 just heretic up -d`. It works for all three parts and
lasts for that one command. It loads the model back onto the graphics card, so expect the game
to stutter or run out of memory while it runs.

On a machine without freeplay installed, none of this changes anything.

## If something goes wrong

| What you see | Cause and fix |
|---|---|
| ask_local or an image job fails, and the error starts `heretic: a game session is open` or `comfy: a game session is open` | A session is still open. If you're done playing, `just game restore`. |
| `just game restore` says `held back llama-heretic` | Not enough GPU memory or RAM is free, usually because the game is still running. Close it and run `just game restore` again. `just game restore --force` skips the check; only use it when you know the game is closed, because loading Heretic next to a running game can freeze the PC (it happened with two models on 2026-11-24). |
| Heretic isn't back after restore | It was parked for an image job when the session started, so freeplay never stopped it. Run `just heretic up -d`. |
| The PC rebooted during a session | The session survives a reboot, and stopped containers stay stopped. Run `just game restore`. |

## Files

| Path | What it holds |
|---|---|
| `~/.config/freeplay/config.toml` | What to keep running, what may be paused |
| `~/.local/state/freeplay/session.json` | The open session: what was stopped and its state before. Deleted when restore brings everything back. |
| `~/.local/state/freeplay/picks.json` | Your ticks from the last checklist |
