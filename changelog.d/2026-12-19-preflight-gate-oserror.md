- preflight-gate hook no longer blocks a Bash call that names a path inside a directory the session
  cannot read (e.g. an agent-owned 0700 dir): that candidate counts as "no config" (inbox request 12-19).
