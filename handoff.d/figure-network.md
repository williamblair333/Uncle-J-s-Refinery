## 2026-12-27: the figure gate's jobs and their network

- `--network` inside `container.options` does nothing (tried on runner 2.2.0 and 6.2.1); `container.network: "none"` works on both. The template, its test and the README now say so.
- The figure repo keeps its own copy of `qf-figure.yml`: it needs the new first step too.
- Reviewed by Gemini; its four findings are fixed: a control file in `/sys/class/net` can no longer fail a good job, a card sorted after `lo` is tested, and nothing may skip the step.
