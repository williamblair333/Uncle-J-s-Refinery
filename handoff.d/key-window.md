## 2027-01-02: a closed window while the key blinks

- `touch()` in `scripts/regent/sign.py` treats SIGHUP and SIGTERM like Ctrl-C, unless the caller ignores them (nohup). `ask()` holds all three back while ssh-keygen starts. Only `kill -9` still leaves a request alive.
