## 2026-12-30: the clean-install gate can run in CI

- `--here` refuses outside a container. The CI job itself is a separate PR, because .gitea/workflows is protected and needs William's Approve.
