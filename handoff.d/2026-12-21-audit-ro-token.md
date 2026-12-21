- q150: after merge, run `scripts/qf-break-glass-audit.sh` once by hand and rebuild the W51 digest. Until q152 lands,
  every merge by `qf-merger` is flagged `raw_merge`: the bot's merges carry no `Merged-by:` line.
