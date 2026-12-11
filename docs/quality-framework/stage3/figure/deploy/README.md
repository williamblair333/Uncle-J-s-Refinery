# QF 3.3 Figure Evidence Gate — Deployment

Templates and lint tests for running the Stage 3 figure evidence gate on an isolated Gitea runner.

## Files

- `qf-figure-bridge.service`: systemd system unit (runs as `ci-qfgate`) exposing `/var/lib/ci-qfgate/qf-figure/gitea.sock` (mode `0600`) and forwarding only to `TCP:127.0.0.1:3000` (Gitea).
- `runner-config.yaml`: Gitea `act_runner` configuration for the `qf-figure` label (`--network none`, `docker_host: "-"`, mounts only `/var/lib/ci-qfgate/qf-figure:/run/qf-figure:ro`).
- `qf-figure.yml`: workflow template vendored into the figure repo at `.gitea/workflows/qf-figure.yml`.
- `test_figure_deploy.py`: offline pytest suite (named apart from stage 2's `test_deploy.py`, since pytest can't collect two modules with one basename in one run) enforcing the isolation, token, and judge-provenance invariants.

## Invariants

- **No network in jobs**: jobs run with `--network none`; the only reachable service is Gitea via `/run/qf-figure/gitea.sock` (mounted `:ro`) bridged to `127.0.0.1:3000`. The local `socat` relay is killed at the end of `fetch` and verified closed before `figures` and `build+check`.
- **No daemon socket in jobs**: `docker_host: "-"` keeps the daemon socket out of job containers (`DOCKER_HOST` is set only on the runner's own container).
- **Token confinement**: `gitea.token` appears only in the `fetch` step's `env`; no later step sees it.
- **No symlinks in PR tree**: `fetch` rejects any `HEAD` tree containing a `120000` symlink entry (`FAIL qf-figure: symlinks in the PR tree`).
- **Base/main judge & unprivileged build**: `evidence_gate.py` is archived from `bill/Uncle-J-s-Refinery` `main` and `check-figure.py` / `check_figure_fc.py` from `BASE_SHA`, then `../judge` is made `root:root` and read-only (`a-w`). Manifests (`../manifests/<name>.toml`, from `BASE_SHA` unless changed in the PR) and `SOURCE.md` are read from git objects only, never from the filesystem. The job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder` (so `builder` cannot rename them). `just cad`, `just patent`, and `check-figure.py` run as `builder` with `env -i`; only `evidence_gate.py` runs as `root` against `../manifests/<name>.toml`.
- **Invention figures skipped**: any figure whose `figures/<name>/SOURCE.md` YAML front matter has a top-level `invention: yes` at column 0 (read from `BASE_SHA` for existing figures, or `HEAD_SHA` for new figures) is skipped (`skip <name>: invention`).

## Threat model & residuals

- **What the gate protects**: catches figure evidence mistakes and isolates the judge (the job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder`, so `builder` cannot rename or tamper with them), `check-figure.py` (runs as `builder` with `env -i` since its C3 check executes PR node export code; only `evidence_gate.py` runs as `root`), symlinks (rejected right after `fetch`, closing symlinked `figures/`, `vendor/`, `out/`, `manifests/`, and `SOURCE.md`), the Gitea token (`fetch` step only, stripped before `builder` runs via `env -i`), the local `socat` relay (closed at the end of `fetch` and verified unreachable before the build), and the Docker daemon (`docker_host: "-"`, `--network none`, `:ro` socket mount).
- **Pre-built output files (residual)**: a PR that vendors pre-built output files (e.g. under `out/`) to match a manifest is a residual that PR diff review must catch.
- **Crossings measurement**: crossings come from the build's own checks JSON; `evidence_gate.py` does not measure crossings itself.
- **PR workflow content (residual)**: a PR's own `.gitea/workflows/qf-figure.yml` runs on `pull_request` before merge protection applies (same residual as Stage 2).

## Deploy on the host

Two steps, both kept outside the repo in the operator's QF drop folder (`stage3/`):

1. `qf-figure-setup.sh` (sudo, once): creates `/var/lib/ci-qfgate/qf-figure` (`0700`, `ci-qfgate:ci-qfgate`),
   installs `qf-figure-bridge.service` from Refinery main only if its sha256 matches the reviewed hash, starts
   it, and proves that only ci-qfgate can reach the socket and that Gitea answers through it. `--undo` removes it.
2. `figure-runner.sh up|status|down` (no sudo): registers the repo-scoped runner with label `qf-figure` and
   `runner-config.yaml`, after checking that `local/qf-figure:1` is on the ci-qfgate daemon.

The job image `local/qf-figure:1` (FreeCAD, node, chromium, poppler, socat, just, and the anatomy library at the
pinned commit, at `$QF_ANATOMY_DIR`) is built on the host and loaded onto the ci-qfgate daemon; jobs never pull.
