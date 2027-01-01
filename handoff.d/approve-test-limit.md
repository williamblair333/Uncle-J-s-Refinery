## 2027-01-01

- CI runs that failed only in `test_failing_or_missing_checks_are_named` were very likely a slow machine, not the branch. Any other
  assert that calls something with `:=` inside it also shows a second call in its failure text, not the one that failed.
