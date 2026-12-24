# Antigravity CLI (agy): headless use from scripts and other agents

Use `agy` to run Gemini from a script or another assistant without opening an interactive session. It runs on a Google AI Pro subscription. Gemini CLI stopped serving personal Google accounts (AI Pro, Ultra, and free) on 2026-06-18. `agy` replaces it.

## Install

```bash
curl -fsSL -o /tmp/agy-install.sh https://antigravity.google/cli/install.sh   # read it, then:
bash /tmp/agy-install.sh && agy          # sign in with the Google AI Pro account
bash features/antigravity/install.sh     # permissions, MCP servers, rules, skills
just agy-login                           # one more sign-in, for jobs: see "The jail" below
```

## Pieces

| File | What it does |
|---|---|
| `install.sh` | Runs the six steps below. Each step merges changes and saves a `.bak` backup. |
| `agy-jail` | The empty root every `ask_agy` job starts in. See "The jail" below. |
| `sandbox-run` | The only way agy runs code. It uses bubblewrap, a tool that limits what a process can see and use. It cuts off network access and gives the process an empty home with only uv mounted inside. Only the current directory is writable. agy's own `--sandbox` keeps network access and the user account (probed 2026-10-26). Find the wrapper in `~/.local/bin`. |
| `permissions.json` | Lists which shell commands and MCP tools agy may use. MCP servers give an assistant access to tools. The list allows read-only shell commands and servers built for reading, including only Serena's read tools. It excludes DuckDB and blocks destructive commands and tools that delete indexes. |
| `apply_permissions.py` | Merges those rules into `~/.gemini/antigravity-cli/settings.json` (keeps agy's own keys). |
| `sync_mcp.py` | Copies Claude's user-scope MCP servers (`~/.claude.json`) into `~/.gemini/config/mcp_config.json` (mode 0600; agy-only servers kept). Always adds the agy-only `fetch` server (pinned `mcp-server-fetch`): agy's own `read_url` is not registered in headless mode. Re-run when registrations change. |
| `agy_file_guard.py` + `install_hooks.py` | A `PreToolUse` hook that enforces the secret-file and `.git/` denies `apply_permissions.py` has to drop (agy's settings can't hold globs or relative paths). See "File guard" below. |
| `install_rules.py` + `rules-block.md` | Marker-delimited block in `~/.gemini/GEMINI.md` that includes `CLAUDE.md` via `@[...](path)` plus the Claude→agy translations. The rest of the file is left alone. |
| `../../scripts/ask_agy.py` | Runs one prompt headless; exit 0 only when the turn really succeeded. |
| `../../scripts/referee.py` | Gemini judges a diff, files or text against a task; JSON verdict, exit 0 pass / 2 fail / 3 unsure / 1 error. See the `referee` skill. |

```bash
.venv/bin/python scripts/ask_agy.py --cwd /path/to/repo "question"
.venv/bin/python scripts/ask_agy.py --cwd /tmp/work --edits "/to-questionnaire ..."
```

Verified live 2026-10-15: jcodemunch `resolve_repo` called from agy; the routing policy's
heading and table quoted back from the rules context, both in this repo and in an untrusted
project (`/opt/proj/voice-line`). agy lost memweave on 2026-11-07, because its store holds
transcripts from local-only projects. Put what agy needs from past sessions in the brief.

## File guard

`permissions.json` denies reading `.env` files, keys and anything named `*secret*` or `*creds*`, and denies writing into `.git/`. agy's `settings.json` can only hold absolute paths without wildcards, so `apply_permissions.py` drops those rules. Headless `ask_agy` jobs are covered anyway because the jail masks the files. Interactive `agy` sessions were not covered until this hook.

`install_hooks.py` (step 6 of `install.sh`) copies `agy_file_guard.py` and `permissions.json` into `~/.gemini/config/refinery-file-guard/` and adds a `refinery-file-guard` entry to `~/.gemini/config/hooks.json`. It uses a copy because the jail mounts `~/.gemini` but not this repo, so jobs in other projects couldn't reach a path in this checkout. Other hooks in that file are kept. Re-running changes nothing.

**What it covers:** agy's `read_file`, `write_file` and `edit_file` tools, plus writes to the guard itself, its policy, `hooks.json`, agy's `settings.json`, and clearance token paths (`/tmp/premortem-cleared-*`, `/run/agy-surface-clear.json`). It also gates surface-file writes (`write_file`, `edit_file`, and best-effort `run_command` writes) using the `surfaces` list in `permissions.json` (mirroring `hooks/discipline/edit-surface-guard.sh`, with the same `/tmp` scratch and `tests/test_*.py` exemptions). It also checks `run_command` lines for those paths, but that check is best effort: `python3 -c "open('.env')"` gets past it. Only an OS sandbox stops that.

**How to clear surface writes:**
- **Interactive `agy`:** run `/pre-mortem` to write `/tmp/premortem-cleared-<conversationId>` (regular file, not a symlink, owned by current user, `{"ts": <epoch>, "status": "PRE-MORTEM-COMPLETE"}`, valid 2 h).
- **Headless `ask_agy(..., edits=True)`:** `ask_agy.py` writes a clearance JSON in the parent and `agy-jail` ro-binds it at `/run/agy-surface-clear.json` (`{"ts": <epoch>, "root": "<worktree realpath>"}`, valid 2 h); writes are allowed only when the target's realpath is under `root`. The hook's `cwd` isn't checked: agy can leave it out of the payload (#644). A denied surface write ends with `Headless check: <why>`. `~/.cache/agy-scratch` is not exempt like `/tmp`: an uncleared job could stage a script there and run it to write the checkout.

**It fails closed:** an unreadable policy, a missing `Path` argument or bad input all get a deny.

**After changing `permissions.json` or the guard,** re-run `bash features/antigravity/install.sh`. The copy doesn't follow `git pull`.

**Undo:** `python3 features/antigravity/install_hooks.py --uninstall` removes the entry and the copy.

**Live check, right after the first install.** The unit tests prove the script; only agy proves agy calls it.

1. Start `agy` and run `/hooks`. `refinery-file-guard` should be listed.
2. Make a scratch folder, put a `.env` and an `ok.txt` in it, and ask agy to read each. The `.env` read should be denied with a reason naming the rule; `ok.txt` should read normally.
3. In a scratch copy of the config, point the hook command at a missing file and try a read with `agy -p`. On 2026-12-08, agy failed open: the read went through with no warning. The doctor check in the runbook below catches a broken guard.
4. Run one `ask_agy` job from another repo to confirm jobs still work.

If any step goes wrong, run the undo command above.

### Runbook

For the file guard (`features/antigravity/agy_file_guard.py`, `features/antigravity/install_hooks.py`, and the doctor probe `features/antigravity/check_file_guard.py`).


- **Get inputs:** agy installed and signed in (see "Install" at the top), `python3` on PATH, and this repo checked out. The policy it enforces is `features/antigravity/permissions.json`.
- **Install:** `bash features/antigravity/install.sh` (step 6), or just this step: `python3 features/antigravity/install_hooks.py`. It prints what it changed, or `no change`.
- **Configure:** the rules come from the `deny` list in `features/antigravity/permissions.json`; edit it there, then install again. `--config-dir` points the installer at a different agy config folder (default `~/.gemini/config`). The hook's 5 s timeout and tool matcher are fixed in `install_hooks.py`.
- **Verify:** `python3 -m pytest -q tests/test_agy_file_guard.py tests/test_agy_install_hooks.py`, then the live check above (`/hooks` lists `refinery-file-guard`; a `.env` read is denied; an `ask_agy` job from another repo still works).
- **Check or repair the installed guard.** Run `bash scripts/refinery-doctor.sh --check agy-file-guard` to verify the hook entry and its files and exercise a denied read. Add `--fix` to rerun the installer. If the hook command was edited for the scratch test, restore it first so the installer recognizes the entry.
- **Undo:** `python3 features/antigravity/install_hooks.py --uninstall` removes the `refinery-file-guard` entry from `~/.gemini/config/hooks.json` and the copied files; the previous `hooks.json` is in `hooks.json.bak`.

## The jail

`ask_agy` starts every job through `agy-jail`, which uses bubblewrap to start the job with an empty view of the filesystem.
Deny rules alone don't keep files private. In a test on 2026-11-07, a rule stopped `read_file` from opening a test file, but `cat` still printed it. The rule applied only to `read_file`. The jail hides files from every tool, not just the ones a rule names. A job sees only its repo (writable), agy's own state, the tools and MCP servers' code
(read-only) and `config/agy-jail-extra.txt`. It refuses to start in a `config/delegate-local-only.txt`
path, or in your home, and masks those paths and secret-named files inside the repo. Its MCP servers
are agy's children, so they're inside too. Indexes and package caches live in
`~/.local/state/agy-jail`, so nothing a job writes there runs outside.

- **agy's own command sandbox is bypassed.** It builds its config from the deny list and refuses the
  `**` globs there ("sandbox configuration error: deny **/.env: globs not supported", agy 1.5.15), so
  such commands never ran. The rules block tells agy to set `BypassSandbox: true`; the jail and the
  allow/deny lists still apply (tested 11-29: `ls -d / ; rm --version` refused with bypass on).
  `enableTerminalSandbox: false` in settings.json has no effect. `ask_agy` fails a job whose command
  hit that error.
- **Policy copy:** the rules block includes `~/.gemini/uncle-j-policy.md`, a copy of `CLAUDE.md` without
  HTML comments or the `~/.claude` install note, so it fits agy's ~24,000-character cap and every job can
  read it. `ask_agy` refreshes it before each job when its content differs.

- **Login:** agy's normal login is in the desktop keyring, over the session bus, which would let a job
  run commands outside (`systemctl --user`). Jobs use a token file instead: run `just agy-login` once
  per host. It lands in `~/.gemini/antigravity-cli/antigravity-oauth-token` (mode 0600).
- **Other repos:** a job can't read a neighbouring repo. Add a read-only path to
  `config/agy-jail-extra.txt`, or `AGY_JAIL_EXTRA` for one host. A path overlapping a local-only one is skipped.
  Code run through `sandbox-run` sees the same extras (the jail passes them in `AGY_JAIL_RO`). A path
  written through a link under `~` is also mounted at the link path, showing only the named folder.
- **Scratch:** each job gets `~/.cache/agy-scratch/<repo name>-<hash of its path>` (returned as `scratch`), writable and kept after the job
  (also inside `sandbox-run`); its path is the first line of agy's prompt. It's agy's output: read
  a script there before running it. Nothing cleans it up yet.
- **Jobs without edits:** commands that go through `sandbox-run` see the repo read-only. A script agy saves in
  `/tmp` can be run there (`python3 /tmp/check.py`); it can't write to the jail's own `/tmp`. The file guard
  refuses scripts in the scratch folder from such a job, so that folder is for notes.
  `apply_permissions.py` gives each listed path a `read_file` allow, so don't add one by hand; rerun it
  (or `install.sh`) after changing the list.
- **Git:** `.git/hooks` and `.git/config` are read-only, since git runs what they name outside, on your
  next command. Tracked secret-named files stay visible: history already shows them, and masking one
  would let `git add` stage it as empty.
- **Not covered:** the network is shared, so localhost services are reachable (Gitea without
  credentials, Ollama). Gitignored files in the job's repo are visible unless they match the masks.
  Running `agy` by hand stays outside the jail. Files a job edits in its repo (scripts, a Makefile, a
  folder already set as `core.hooksPath`) run when you run them, so review its changes as usual.

Verified 2026-11-07 with real agy jobs: `cat`, `read_file`, jcodemunch `index_folder` and serena
`activate_project` on hidden paths all returned nothing, while `fetch`, context7 and the job folder worked.

## Why the wrapper exists

In print mode, which runs a prompt without the interactive interface, agy exits 0 with `status: SUCCESS` even when the work did not happen:

- **Deny rule hit:** the tool step ends in `ERROR`, `denied_actions` stays empty, and the
  model often answers "DONE" anyway.
- **Command on neither list.** agy sets `denied_actions` and returns an empty response. This is a soft deny.

`ask_agy.py` reads the events agy emits as it works. If it detects either kind of denial, it fails and names the command.

A soft deny also ends the turn. So if a prompt says "check it yourself" and the model runs `python` or `pytest`, which aren't allowed, the answer comes back empty. `referee.py` reads the allowed commands from `permissions.json` and names them in its prompt.

## Models

`agy models` lists Gemini 3.8 Flash (low/medium/high), Claude Opus and Sonnet 5.5, and
GPT-OSS 120B, and the stream doesn't say which one ran. Pass `--model` whenever the
provider matters. `referee.py` pins `gemini-3.8-flash-medium` and refuses `claude-*`. On a
10 KB file review the default model was still thinking at the 4-minute timeout (~32k thinking
tokens); Flash medium answered in about 3.5 minutes.

## Verified behaviour (agy 1.3.5, 2026-10-15)

Re-run these after an agy update: it self-updates and rule matching is closed source.

| Probe | Result |
|---|---|
| `ls -la` (allowed) | runs |
| `ls; touch X` (touch denied) | blocked: "Matches user-configured deny rule" |
| `ls && mkdir X` (mkdir on no list) | soft-denied, nothing created |
| `ls $(touch X)`, `echo x \| xargs touch X` | denied |
| `cat /etc/hostname > ~/file` (write outside workspace) | denied, nothing written |

Each part of a compound command is checked separately, so allowing `ls` does not allow
what is chained after it.

## Skills

agy reads `~/.gemini/skills` (linked by `scripts/skill-link.sh`). `/skills` lists all of
ours, but in print mode only agy's built-ins sit in the model's context, so our skills do
not fire on their own: invoke them by name (`/teach`, `/to-questionnaire ...`).
