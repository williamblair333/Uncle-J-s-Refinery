- QF review runner: `docker_host` is now `"-"`, so jobs no longer get the docker daemon socket (a probe found
  it inside qf-review jobs). A lint test enforces it and rejects host networking, `--privileged` and socket
  mounts in the runner options. The README also documents keeper containers that protect the job image from
  the daily image prune.
- The review runner lint is now an allowlist: options must be exactly the qf-review mount, and container.network stays unset.
