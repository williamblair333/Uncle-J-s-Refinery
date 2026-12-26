## 2026-12-25

- A test run now fails when a test leaves a process running, and names it. Such a process keeps its port and memory until someone finds it, as a test's chat server did on 2026-10-22. It is found by its folder or its command line, so one that uses neither isn't seen. Linux only.
- `preflight_gate.py` stops the whole check when it runs past its time limit or the hook is stopped. It stopped only the shell, so whatever the check had started, such as a test suite, could go on after the refusal.
