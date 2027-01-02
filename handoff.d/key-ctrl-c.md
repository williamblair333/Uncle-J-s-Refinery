## 2027-01-02: Ctrl-C while ssh-keygen starts

- `test_ctrl_c_while_the_key_blinks_posts_nothing` failed once in a loaded suite run. It was the tool, not the test: an interrupt between the start of ssh-keygen and the `try` left it alive in its own session. In a sweep of 80 interrupts 0 to 4 ms after the words appeared, 3 left it alive.
- `ask()` in `scripts/regent/sign.py` holds SIGINT back while the process starts. Still open: closing the terminal window (SIGHUP) doesn't end the request; it stops by itself after about 30 seconds.
