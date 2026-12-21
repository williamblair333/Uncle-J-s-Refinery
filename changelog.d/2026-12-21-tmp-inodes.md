## 2026-12-21 — Test runs no longer fill /tmp

- **Fixed:** a passing test run now deletes its temporary files. pytest used to keep the last three runs, about 167,000 files each, and couldn't delete folders that some tests had made read-only. On 2026-12-21 this helped use up every inode in /tmp, so no session could start a command and a CI job failed. Failed tests still keep their folders, from the last run only.
- **Added:** `healthcheck.sh` warns when /tmp has used 80% of its inodes or its bytes, and names the three largest folders by file count.
- **Changed:** the health check's "no host reports" line now gives the `--collect` command for the main PC.
