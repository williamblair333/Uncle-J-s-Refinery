- q127 agy guard false positive. After merge the fix reaches agy and Codex only when their
  installers recopy the guard (the copies do not follow git pull):
  `python3 features/antigravity/install_hooks.py` and `python3 features/codex/install_hooks.py`.
  Known safe-side false positives left (Codex review r3): an argument whose basename is a write
  verb (`printf %s /usr/bin/install justfile`), `eval` as data (`printf %s eval 'cp a f'`),
  `sed -n p -- -input f`, a nested `sh -c '... > /tmp/x'` escalating the outer command.
  Known gaps of a token guard (docstring): node -e / perl -e with a computed name, git stash pop /
  reset --hard / apply, runtime-built paths. The OS sandbox (agy-jail / bwrap) is the real boundary.
  r5: verify with `pytest tests/test_codex_install.py tests/test_agy_file_guard.py` (the Codex install test exercises this guard; preflight did not select it).
