## 2027-01-01

### Fixed
- The alternatives gate no longer asks for a scan before a `git clone` of a local folder (`/...`, `./...`, `~/...`,
  `file:///...`). 12 of its 18 refusals in 30 days were such clones.

### Changed
- `STANDARDS.md`, behaviour-bench-per-hook: what 30 days of live refusals show for the hooks that had no bench.
