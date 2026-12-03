# Stage 1 item 2: off-machine Gitea backup (closed 2026-12-03)

The full record, with storage locations and key handling, is kept privately on dma64
(`review/quality-framework/ITEM2-BACKUP-full.md`, gitignored).

## What exists

- **Method:** Autark's `scripts/offsite.py`, reused with `AUTARK_OFFSITE_NAME=gitea` (autark PR #218). A slim dump
  (`gitea-infra` `scripts/offsite-dump.sh`, PR #34) holds repositories + database only. Attachments (release
  downloads, about 8 GB) and CI artifacts (about 3.4 GB) are excluded because they can be rebuilt.
- **Encryption:** age, to a public key. The machine that makes the backup holds only the public key; the private
  key is kept off it.
- **Where:** off-machine cloud storage, keep = 5.
- **No schedule yet.** No cron until both PRs are merged and a free-space check is decided under the freeze.

## First copy

1,613 MB. Uploaded and read back byte for byte.

## Restore test (another host, Gitea 1.27.0, container with no network, mirror/cron/mail/Actions off)

| Check | Result |
|---|---|
| Archive manifest | 4/4 files match |
| Database | SQLite at the live path; health check pass; no migration or repair warnings |
| Repositories | 85 of 85, the same names as the live snapshot |
| `git fsck` | all 85 repositories, 0 failures |
| PRs | identical by number, title, merged flag and state: spore 35, gitea-infra 33, autark 217 |
| Branch protection | canary `main` rule restored; a direct commit to `main` through the API refused (403) |
| Cleanup | container removed; decrypted files deleted |

**Known limit (accepted by William):** a refused `git push` to a protected branch wasn't tested; the session's push
guard blocks that command. It's covered by item 4's acceptance test "the bot can't push to main", on the live
instance.

## Handling

The copy holds Gitea's configuration and secrets as well as the data, so it's only as safe as the age private key.
Restores must run with no network (`--network none`), so restored push mirrors can't push stale code.

The scratch repo `bill/qf-restore-canary` stays for future restore and gate tests.
