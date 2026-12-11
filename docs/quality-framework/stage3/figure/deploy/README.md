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
- **Base/main judge & unprivileged build**: `evidence_gate.py` is archived from `bill/Uncle-J-s-Refinery` `main` and `check-figure.py` / `check_figure_fc.py` from `BASE_SHA`, then `../judge` is made `root:root` and read-only (`a-w`). Manifests (`../manifests/<name>.toml`, from `BASE_SHA` unless changed in the PR) and `SOURCE.md` are read from git objects only, never from the filesystem. The job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder` (so `builder` cannot rename them).
- **The builder never sees git metadata**: before the build, `.git` moves to `../src.git` (root, `0700`). Later git calls name it explicitly (`--git-dir=../src.git`, or `GIT_DIR` for the checker with `safe.directory` set to that exact path, never `*`). So a planted `core.fsmonitor` or `core.hooksPath` has nowhere to live. After the build, every nested `.git` the build could have made is deleted, and so is every builder-owned file in `/tmp`, `/var/tmp` and `/dev/shm`. The job fails if the workspace itself sits in one of those, or if a builder file survives. A git self-check as `checker` fails the job loudly, rather than letting check-figure's git-based checks skip quietly.
- **Three users, three phases**: `just cad` and `just patent` run as `builder` (`HOME=/tmp/builder`, `env -i`) for every figure first. The job sends `SIGKILL` to `builder` processes and checks for non-zombie threads in up to five rounds, stopping early when none remain and failing if any survive the last round. Next, a symlinked `out/` or any symlink under it fails the job, the checkout is chowned to root, `scripts/` is replaced with the `BASE_SHA` copy, and the whole checkout is made read-only. `check-figure.py` then runs as `checker` (created at job start; fresh `HOME`, `python3 -E -s`, `--no-write`), so nothing the build planted in builder's HOME, such as `usercustomize.py`, a `.pth` file or a FreeCAD `Mod`, loads into it. The job cleans up `checker` processes the same way. Both cleanup loops match processes by effective or real UID, so a setuid child of `builder` cannot escape the kill or the survivor check. Both checks ignore zombie threads, including when another thread in the same process is still active and must be counted separately. Last, `evidence_gate.py` runs as `qfgate` with `python3 -I` against `../manifests/<name>.toml`. Nothing judges as root.
- **Invention figures skipped**: any figure whose `figures/<name>/SOURCE.md` YAML front matter has a top-level `invention: yes` at column 0 (read from `BASE_SHA` for existing figures, or `HEAD_SHA` for new figures) is skipped (`skip <name>: invention`).

## Threat model & residuals

- **Process cleanup race (residual)**: A process forking faster than the kill rounds could still slip through. Per-phase cgroups with `cgroup.kill` are the full fix and require runner changes.
- **What the gate protects**: catches figure evidence mistakes and isolates the judge (the job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder`, so `builder` cannot rename or tamper with them), the build from the judges (separate users and homes, builder processes killed and the tree made read-only before any check), symlinks (rejected right after `fetch`, closing symlinked `figures/`, `vendor/`, `out/`, `manifests/`, and `SOURCE.md`), the Gitea token (`fetch` step only, stripped before `builder` runs via `env -i`), the local `socat` relay (closed at the end of `fetch` and verified unreachable before the build), and the Docker daemon (`docker_host: "-"`, `--network none`, `:ro` socket mount).
- **Pre-built output files (residual)**: a PR that vendors pre-built output files (e.g. under `out/`) to match a manifest is a residual that PR diff review must catch.
- **Crossings measurement**: crossings come from the build's own checks JSON; `evidence_gate.py` does not measure crossings itself.
- **A PR that edits `evidence.toml` supplies its own expected hashes**: by design, a changed figure needs a new manifest, and the reviewer sees the toml diff. A PASS means "the build reproduces the manifest in this PR", not "the figure didn't change".
- **Replay (residual)**: `build.mjs` and the recipes are PR code, so a PR can change a figure's source and still emit its old outputs. A matching manifest can't prove the generator was run faithfully. PR diff review must catch it, as with vendored pre-built outputs.
- **Crossings are self-reported (residual)**: the checks JSON comes from the build. The gate requires exactly one entry per figure (ids 1..N, no duplicates) and 0 in each, but doesn't measure geometry itself.
- **check-figure runs figure code (residual)**: its rebuild check runs the PR's `build.mjs` under node as `checker` (with `scripts/` from `BASE_SHA`). That code could interfere with the rest of that `check-figure.py` run, the figure repo's policy layer. It can't reach `evidence_gate.py`: every `checker` process is killed first, and `qfgate` is a separate user.
- **New invention figures skip the gate (by design)**: a figure added with top-level `invention: yes` is never built in CI, because invention material stays local. A PR that adds one passes this gate untouched, so the reviewer must confirm the invention flag is genuine.
- **Legacy figures aren't gated yet (residual)**: a figure dir that exists at `BASE_SHA` with no `SOURCE.md` at `BASE_SHA` is skipped (`skip <n>: legacy (no SOURCE.md at base)`). Both facts are read from BASE, so a PR that deletes a gated figure's `SOURCE.md` stays gated. A new figure without `SOURCE.md` fails the job. A figure that is gated at BASE (a regular `SOURCE.md`, not an invention) and is removed or moved in the PR also fails the job, so a gated figure can't be moved into a legacy dir to escape. Every lookup is a checked `git ls-tree`: a git error stops the job instead of reading as "absent", and only a tree counts as a figure dir and only a regular blob as `SOURCE.md` or `evidence.toml`. A legacy figure enters the gate once a merged PR gives it a `SOURCE.md` and an `evidence.toml`. Until then, changes to it are reviewed by hand. On 2026-12-11 that was bloom-a, bloom-b and token-bucket in anatomy-lab.
- **Every manifest read is checked first**: a selected figure with no `evidence.toml` at BASE or HEAD fails with `FAIL qf-figure: figures/<n>/evidence.toml missing`, and one the PR deletes fails with `... deleted in this PR`. No `git show` runs on a path that wasn't confirmed to exist. The first live run (anatomy-lab #7) died on a bare git error here instead.
- **pdftoppm on a builder-made PDF (residual, low)**: `evidence_gate.py` renders the PDF as `qfgate`, not root, and can't open the `0600` Gitea socket. A poppler bug would land in an unprivileged, network-less user.
- **PR workflow content (residual, the largest)**: a PR's own `.gitea/workflows/qf-figure.yml` runs on `pull_request` before merge protection applies (same residual as Stage 2). A PR that rewrites the workflow can skip every check above and fake its own status, but it can't land: branch protection's protected-file pattern `.gitea/workflows/**` refuses to merge a PR that changes it. **Rollout precondition, not optional:** before this gate counts, anatomy-lab `main` must protect `.gitea/workflows/**` (it already does, as of 12-11) AND require the `qf-figure` status check (not yet set). qf-voice already has both for stage 2.

## Deploy on the host

Two steps, both kept outside the repo in the operator's QF drop folder (`stage3/`):

1. `qf-figure-setup.sh` (sudo, once): creates `/var/lib/ci-qfgate/qf-figure` (`0700`, `ci-qfgate:ci-qfgate`),
   installs `qf-figure-bridge.service` from Refinery main only if its sha256 matches the reviewed hash, starts
   it, and proves that only ci-qfgate can reach the socket and that Gitea answers through it. `--undo` removes it.
2. `figure-runner.sh up|status|down` (no sudo): registers the repo-scoped runner with label `qf-figure` and
   `runner-config.yaml`, after checking that `local/qf-figure:1` is on the ci-qfgate daemon.

The job image `local/qf-figure:1` (FreeCAD, node, chromium, poppler, socat, just, and the anatomy library at the
pinned commit, at `$QF_ANATOMY_DIR`) is built on the host and loaded onto the ci-qfgate daemon; jobs never pull.
