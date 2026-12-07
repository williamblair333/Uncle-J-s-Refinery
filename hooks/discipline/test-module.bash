# Shared test-module rule for the Edit/Write and Bash surface guards.
is_test_module() {
  local f="$1" b
  b="$(basename "$f")"
  case "$f" in */hooks/*|*/scripts/*|*/features/*) return 1 ;; esac
  case "$f" in */tests/*|*/test/*) ;; *) return 1 ;; esac
  [[ "$b" == test_*.py || "$b" == *_test.py ]]
}
