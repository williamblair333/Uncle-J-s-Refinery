## 2026-12-08 — agy file guard merged, not yet installed or live-checked

- The guard is in the repo but nobody has run `bash features/antigravity/install.sh` with it yet. After William runs it, do the 4-step live check in `features/antigravity/README.md` ("File guard") before claiming interactive agy is covered. Step 3 (does agy fail open or closed when the hook can't run) has never been observed; write the answer into the README.
- If agy or `ask_agy` breaks after install: `python3 features/antigravity/install_hooks.py --uninstall`.
- Pre-existing red on main, not from this PR: `tests/test_delete_guard.py::test_allows[for f in a b; do rm -f /tmp/$f.txt; done]` (delete-guard now blocks a `/tmp/$f` loop it is supposed to allow).
- Codex reviewed twice (codex-021 guard; installer findings 1-5 fixed in the second commit, review-2 findings in the third: exact-entry ownership, CLI preflight on the captured bytes).
