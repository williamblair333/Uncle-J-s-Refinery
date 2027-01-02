## 2027-01-02

- **The health check says "ok" for an offline copy only after it has rebuilt the environment.** The weekly job builds the copies and then tries each one offline, but only the build's date was read, so a copy that couldn't be rebuilt looked fine. A successful trial now leaves its date in `state/wheelhouse/<venv>/verified-at`.
- **An environment on the system's Python is refused with a clear message.** The job would have packed all of `/usr` as "the interpreter".
- After the update each host warns "built but not proven" until its next weekly run, or until `just wheelhouse verify`.
