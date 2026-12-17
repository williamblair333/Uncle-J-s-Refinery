- agy/Codex file guard (`features/antigravity/agy_file_guard.py`, q127): read-only commands that
  only mention a surface file (`rg foo install.sh`, `rg 'a->b' justfile`, `grep x f 2>/dev/null`)
  are no longer denied as surface writes. Write verbs match whole words (not `install` inside
  `install.sh`), redirects count only outside quotes, and grep/rg pattern arguments are data
  unless rg has `--pre`. Real writes stay denied: write intent is still command-wide, `sh -c` /
  `eval` strings are checked recursively, and rsync, patch, sponge, unlink, shred, perl/ruby -i,
  curl -o, wget, git write subcommands and find -delete/-fprint now count as writes. A check
  that raises now denies.
