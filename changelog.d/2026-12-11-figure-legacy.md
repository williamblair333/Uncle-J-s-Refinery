- QF 3.3 figure workflow: figures that existed before the gate with no `SOURCE.md` (read from BASE) are skipped
  as legacy. A new figure without `SOURCE.md` fails. A missing or deleted `evidence.toml` gives a clear FAIL
  instead of a git error. Found by the first live run on anatomy-lab (#7).
  A gated figure that is removed or moved in a PR fails too, and every git lookup is checked.
