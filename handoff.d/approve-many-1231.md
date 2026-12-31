## 2026-12-31 — `just approvals`: one touch for every pull request that waits

- Asked for by William on 12-31. How it works: `docs/regent.md`, "All of them at once".
- **After the merge, in this order:** the merge bot's update (a fresh `~/qfmc`, then `apply` and `probe-and-enable`: `scripts/qf_merge/README.md`, William), then the desk
  (`scripts/regent/install-desk.sh`, as `agent`). `just approve` works the whole time.
- Proven on a real Gitea 28.5.0 in a container (list, one signature, two merges). Not proven: a real touch for two or more pull requests.
