## 2027-01-02: follow-up to the nightly jobs PR (#1131)

- `healthcheck-notify.sh` writes the check's output to a temp file, removed on every way out except a `kill -9`. `rotate_state.py` looks for a leftover `.rotating` file before it looks at the size.
