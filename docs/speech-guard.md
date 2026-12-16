# Speech guard

Every project speaks to William through `qf-voice [--id X] -- TEXT` (or `scripts/qf-alert.sh` for Telegram plus
voice). The voice is set once, in `~/.config/qf-voice/config.toml` (today: Piper `spike`). `scripts/speech_guard.py`
flags any project that calls spd-say, espeak, espeak-ng, festival, paplay, aplay or pw-play itself.

## Runbook

### Get inputs
- The repo list: `config/qf-drift-repos.txt` (William's repos, one per line). The guard looks for each under
  `/opt/proj/<name>`.
- The allowlist: `config/speech-guard-allow.txt` (a repo name, or `repo:path`, with the reason in a comment).

### Install
Nothing to install. The guard is stdlib Python 3 and ships with the Refinery. `just doctor` runs it as the
`speech-guard` check.

### Configure
- To allow a new speaker, add a line to `config/speech-guard-allow.txt` with the reason, in a PR.
- Overrides for tests or another layout: `SPEECH_GUARD_ROOT`, `SPEECH_GUARD_REPOS_FILE`,
  `SPEECH_GUARD_ALLOW_FILE`, or the `--root`, `--repos-file`, `--allow-file` flags. `--repo-path P --name N`
  scans one checkout (CI uses this).

### Verify
- Terminal: `python3 scripts/speech_guard.py` prints `OK no direct speech calls in N repo(s)` and exits 0. A hit
  prints `repo:path:line: text` and exits 1; a config error exits 2. Repos not on this host are named on a
  `skipped` line.
- Through the doctor: `bash scripts/refinery-doctor.sh --check speech-guard` shows `OK` or `MIGRATION AVAILABLE`
  with each hit.
- Browser: none; this is a local check with no web page.

### Undo
Remove the `run_check speech-guard` line from `scripts/refinery-doctor.sh` (or revert the PR). The guard writes
nothing, so there is no state to clean up.

## Fixing a hit
Replace the call with `qf-voice -- "TEXT"` (shell) or `subprocess.run(["qf-voice", "--", text])` (Python). If the
program is itself a speaker, allowlist it instead and say why.
