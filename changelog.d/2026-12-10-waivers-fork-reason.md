## 2026-12-10 — QF waivers: clear reason when reviews can't be read (AT9 #52)

- **Fixed:** a fork PR into a private repo gets 404 on every PR endpoint with the job token, so the waivers gate failed with "review lookup failed (HTTPError)". On 401/403/404 it now fails closed with "cannot verify bill approval: job token can't read this PR's reviews (HTTP n; a fork PR into a private repo gets this)". Other errors keep the generic reason. Codex-reviewed.
