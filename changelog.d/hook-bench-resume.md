## 2027-01-01

### Changed
- `just hook-bench --event SessionStart` counts resumed and cleared sessions, which the transcripts do record, and lists
  what every session-start hook really printed, including the hooks that aren't replayed.

### Fixed
- The session-start message shows the failing health check with its fix. It used to show the last five lines, so in
  14 days 17 failures came with an unrelated "OK" and warnings were cut off. It now also counts the warnings.
- jcodemunch's `hook-sessionstart` is no longer registered, and `scripts/refinery-doctor.sh --fix` and `install.sh` take it
  out. After a compaction or resume it showed "restored" searches from a journal that all sessions on the host share:
  26 of 34 such messages in 14 days were another session's, often from another project.
- The hook bench's row in STANDARDS.md says what is measured now.
