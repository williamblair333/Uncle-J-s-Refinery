## 2026-12-19 — sandbox-run on hosts with a standalone uv

- tc-vmh-01's uv is the standalone binary (`~/.local/bin/uv`, a plain file), unlike dma64's pipx symlink. Before this fix every sandboxed agy code run there failed and 8 sandbox tests failed, so the push gate blocked any change that selected them. If a new host shows bwrap "destination exists and is not a symlink", check `ls -la ~/.local/bin/uv` first.
