- agy/Codex file guard (`features/antigravity/agy_file_guard.py`, q127): read-only commands that
  only mention a surface file (`rg foo install.sh`, `rg 'a->b' justfile`, `grep x f 2>/dev/null`)
  are no longer denied as surface writes. Write verbs match whole words (not `install` inside
  `install.sh`), redirects count only outside quotes, and grep/rg pattern arguments are data
  unless rg has `--pre`. Real writes stay denied: write intent is still command-wide, `sh -c` /
  `eval` strings are checked recursively, and rsync, patch, sponge, unlink, shred, perl/ruby -i,
  curl -o, wget, git write subcommands and find -delete/-fprint now count as writes. A check
  that raises now denies.
  Review r4 (manager): the rule is now an allowlist. A command that names a guarded path is
  write-checked as a whole unless every simple command in it is known read-only (cat, head, tail,
  less, wc, stat, diff, cmp, ls, grep/rg without --pre, `sed -n Np`, git log/diff/show/status/
  blame without --output). awk -i inplace, sort -o, tar -x, vim/ex/ed and the like deny again.
  Review r5 (CI): the Codex guard keeps its own read-only allowlist (_check_command read_only_allowlist=False); an interpreter's script operand is executed, not written, so `python3 scripts/x.py` / `bash install.sh` are allowed (later operands still checked); agy allows file, tree, find and git ls-files without their write options.
