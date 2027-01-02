## 2027-01-02

- **The download gate understands a folder held in a variable.** `W=/some/folder; git clone $W copy` was refused as a download. It still refuses when the variable holds a web address, or something only the shell knows. The same goes for a variable that anything else in the command may have set.
- **The refusal that asks for a pre-mortem names the session id.** The last step of the pre-mortem needs it, and until now it had to be looked up.
