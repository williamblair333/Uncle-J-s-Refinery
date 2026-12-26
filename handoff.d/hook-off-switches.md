## 2026-12-29: eight more hook switches

- delegate-trouble, grep-guard, offload-check, ram-gate, self-work-budget, stall-guard, unpushed-warn and verify-before-delegate now stop at once when their setting is `off`.
- pipe-to-shell-guard has none on purpose: a project's own settings file could then turn it off. A switch file like the other blocking guards have would close the kill-switch standard; it needs the installer to wire it.
- `scripts/hook_switches.py` also reads the settings of the neighbouring projects and says "in PROJECT only". A file it cannot read shows as UNREAD.
