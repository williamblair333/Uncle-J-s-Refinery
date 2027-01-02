## 2027-01-02: the pre-mortem refusal names the session id

- `surface-write-guard.sh` adds the session id to its refusal when the id is plain text.
- Tried and dropped: letting the download gate read variables (`W=/folder; git clone $W copy`). Two review rounds each found ordinary commands that got a foreign download through, because only a real shell knows what a variable holds. The gate still refuses a variable; write the folder out in full.
