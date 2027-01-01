## 2027-01-01: alternatives gate and redirections

- `segments()` in `features/prompt-triggers/alternatives_gate.py` drops redirections before the target is read. Real downloads behind one are still refused.
- The first version let `echo ">"; git clone URL` pass: shlex takes the quotes off, and the redirection swallowed the `;`. Found in agent's review; separators are looked at first now.
