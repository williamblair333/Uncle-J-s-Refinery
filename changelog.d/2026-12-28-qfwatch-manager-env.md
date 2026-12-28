## 2026-12-28

- qfwatch: the manager target now sets `QFWATCH_TARGET` in the window it opens, as the worker target did. Without it the 70% notice told the manager to ask William for a restart, and the PreCompact backstop did nothing there. A test holds it for every shipped target.
