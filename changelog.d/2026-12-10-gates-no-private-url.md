## 2026-12-10 — QF gates: no private IP in the vendored code; Gitea URL from the environment

- `common.py` had `DEFAULT_GITEA_URL` with a private IP, which failed a consumer's (spore's) local privacy test. The URL now comes from `GITEA_URL`, `GITEA_SERVER_URL` or `GITHUB_SERVER_URL`; none (or a non-http value) fails closed, and the waivers gate says "no Gitea URL (set GITEA_URL)" instead of a generic error. A guard test keeps private IPv4 literals out of the gates.
- r2 (review): the URL must parse with a host and carry no user or password; the error names the variable, never the value.
