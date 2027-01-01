## 2027-01-01

### Changed
- `just hook-bench --event SessionStart` counts resumed and cleared sessions, which the transcripts do record, and lists
  what every session-start hook really printed, including the hooks that aren't replayed.

### Fixed
- The session-start message shows the failing health check with its fix. It used to show the last five lines, so in
  14 days 17 failures came with an unrelated "OK" and warnings were cut off. It now also counts the warnings.
