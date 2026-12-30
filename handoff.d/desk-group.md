## 2026-12-30: the approval desk on dma64

- The first install of the desk ran, but `bill` couldn't read its answers. As `agent`: remove that desk first (`--undo` of the new installer), because its folder keeps the wrong group, then install again.
- Then `just approve --check` must say `desk: running`, and `just approve hearth 43 --dry-run` must show the pull request.
