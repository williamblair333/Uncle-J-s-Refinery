## 2026-12-27

- Figure gate template: the runner config now sets `container.network: "none"`. The runner ignores `--network none` inside `container.options`. The workflow's first step stops the job if it has a network card other than `lo`. It reads the list from `/proc/net/dev`.
