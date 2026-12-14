# Retiring a project

Use this checklist when a project is finished or abandoned. The aim: nothing keeps running for it, nothing
can still log in as it, and a future session can find out what it was and where its pieces went.

Start with the dry run. It changes nothing:

```
just retire /opt/proj/<project>
```

It prints one line per step: `DONE`, `TODO`, `MANUAL` (it can't check this) or `UNKNOWN` (the check couldn't
run, for example because Gitea is down). It exits 1 while any step is `TODO`. Lines that mention the project
are named by source and line number only, never quoted, because crontab and unit lines can hold secrets.
Add `--no-forge` to skip the Gitea check, and `--name N` when the directory name isn't the project's name.

## The steps

Do them in this order, then run the dry run again until only `MANUAL` is left and you've done that by hand.

1. **Stop what runs on a schedule.** `crontab -l` and remove every line for the project (`crontab -e`).
   Check: the dry run's `crontab` line says `DONE`.
2. **Stop timers and units.** For each unit the dry run names:
   `systemctl --user disable --now <unit>`, then delete its file from `~/.config/systemd/user/` and run
   `systemctl --user daemon-reload`. System units under `/etc/systemd/system/` need sudo; hand those steps to
   William.
3. **Revoke tokens and keys (MANUAL).** The dry run can't see these. Look in the project's `.env` files,
   `~/.config/<project>/`, Gitea (Settings > Applications, and the repo's deploy keys and Actions secrets),
   and any service it logged into. Revoke each one at the service, then delete the local copy.
4. **Update HANDOFF.md.** Add a `## Retired` section: the date, why, and where each piece went (data,
   code that moved to another repo, services that took over its job).
5. **Write the memweave note.** Create `~/.uncle-j-memory/memory/retired-<project>.md` with the same three
   things. The nightly memweave sync indexes it, so later sessions find it with `memory_search`.
6. **Archive the repo on Gitea.** Settings > Danger Zone > Archive this repository, or by API:
   `PATCH /api/v1/repos/<owner>/<repo>` with `{"archived": true}`. Archiving is reversible: un-archive in the
   same place. Do this last, after the HANDOFF commit has landed.

Undo for the whole retirement: un-archive the repo, restore the crontab lines and unit files (from git
history or your notes), and issue new tokens. Revoked tokens can't be brought back.
