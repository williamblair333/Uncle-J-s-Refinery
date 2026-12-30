## 2026-12-30: the clean-install gate can run in CI

- `--here` refuses outside a container. The CI job itself is a separate PR, because .gitea/workflows is protected and needs William's Approve.
- The CI image runs the install under Python 3.12 (`UV_PYTHON` in ci.yml); the PC's gate runs it under 3.11, so both are covered.
- Both lists of changed files use `--no-renames`: git otherwise lists a moved file only under its new name.
