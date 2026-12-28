# QF 3.3 Figure Evidence Gate — Deployment

Templates and offline tests for running the Stage 3 figure evidence gate on an isolated Gitea runner.

## Files

- `qf-figure-bridge.service`: systemd system unit (runs as `ci-qfgate`) exposing `/var/lib/ci-qfgate/qf-figure/gitea.sock` (mode `0600`) and forwarding only to `TCP:127.0.0.1:3000` (Gitea).
- `runner-config.yaml`: Gitea `act_runner` configuration for the `qf-figure` label (`network: "none"`, `docker_host: "-"`, mounts only `/var/lib/ci-qfgate/qf-figure:/run/qf-figure:ro`).
- `qf-figure.yml`: workflow template vendored into the figure repo at `.gitea/workflows/qf-figure.yml`.
- `test_figure_deploy.py`: offline pytest suite (named apart from stage 2's `test_deploy.py`, since pytest can't collect two modules with one basename in one run) enforcing the isolation, token, and judge-provenance invariants.

## Invariants

- **No network in jobs**: jobs run with `container.network: "none"`, and the workflow's first step fails if the job has any network card besides `lo`. A `--network` inside `container.options` does nothing: the runner ignores it. The only reachable service is Gitea via `/run/qf-figure/gitea.sock` (mounted `:ro`) bridged to `127.0.0.1:3000`. The local `socat` relay is killed at the end of `fetch` and verified closed before `figures` and `build+check`.
- **No daemon socket in jobs**: `docker_host: "-"` keeps the daemon socket out of job containers (`DOCKER_HOST` is set only on the runner's own container).
- **Token confinement**: `gitea.token` appears only in the `fetch` step's `env`; no later step sees it.
- **No symlinks in PR tree**: `fetch` rejects any `HEAD` tree containing a `120000` symlink entry (`FAIL qf-figure: symlinks in the PR tree`).
- **Base/main judge & unprivileged build**: `evidence_gate.py` is archived from `bill/Uncle-J-s-Refinery` `main` and `check-figure.py` / `check_figure_fc.py` from `BASE_SHA`, then `../judge` is made `root:root` and read-only (`a-w`). Manifests (`../manifests/<name>.toml`, from `BASE_SHA` unless changed in the PR) and `SOURCE.md` are read from git objects only, never from the filesystem. The job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder` (so `builder` cannot rename them).
- **The builder never sees checkout git metadata**: before the build, `.git` moves to `../src.git` (root, `0700`). Later checkout git calls name it explicitly (`--git-dir=../src.git`, or `GIT_DIR` for the checker with `safe.directory` set to that exact path, never `*`). So a planted `core.fsmonitor` or `core.hooksPath` has nowhere to live. After the build, every nested `.git` the build could have made is deleted, and so is every builder-owned file in `/tmp`, `/var/tmp` and `/dev/shm`. The job fails if the workspace itself sits in one of those, or if a builder file survives. A git self-check as `checker` fails the job loudly, rather than letting check-figure's git-based checks skip quietly.
- **Process cleanup** runs after export, after each measurement and after the checker. Each loop sends SIGKILL by effective and real UID, then checks individual threads by both UIDs. It ignores zombies, stops when no live threads remain and fails after five rounds with survivors. Unexpected process listing errors stop the job.
- **Invention tripwire (QF 3.5)** fails the PR if any `figures/*/SOURCE.md` at HEAD has a top-level `invention: yes` in its YAML front matter, even for unchanged figures and repositories without mirrors. It reports only the count.
- **Mirror backstop** fails if HEAD contains any path under top-level `inventions/` and either BASE or HEAD lists a push mirror in `.quality/mirrors.txt`. Missing files, blank lines and comments starting with `#` contribute no entries. The check examines tree names only and prints none.

## Build and check

Before export, root archives BASE `scripts/` and `justfile` into a separate read-only `../tooling` directory. The workflow mirrors the commands in BASE `scripts/to-cad.sh` and `scripts/patent.sh`. If either SHA256 differs, the job exits 2 before running PR code. Review the wrapper changes, update the phase commands and set `TOCAD_SHA256` and `PATENT_SH_SHA256` in `build+check` to the reviewed files' SHA256 values.

1. **Phase A** runs the BASE exporter and PR figure program as `builder` with `HOME=/tmp/builder`, then restores the vendor examples. All selected figures export before builder cleanup. Both phases use `env -i` and the fixed system PATH. The job checks that builder cannot write to those directories.
2. **Hand-off** runs as root with isolated Python. Each `out/<name>/solids.json` must be a regular file of at most 64 MiB containing a JSON array or object. Symlinks anywhere under or at `out/` fail the build. Root copies the validated bytes to `../measure/<name>/solids.json` with mode `0444` and discards the checkout output tree.
3. **Phase B** runs FreeCAD and Chrome as `qfgate` from the private measurement directory using the separate BASE scripts. The directory, fresh home and temporary directory are each mode `0700`. After process cleanup, root copies the measured results into the checkout for the policy checker.
4. **Checks** run after root restores BASE scripts and locks the checkout. With a separate home, `checker` runs `python3 -E -s ../judge/check-figure.py` with `--no-write`. After checker cleanup, `qfgate` runs the pinned gate with `python3 -I`, the staged manifest and tracked numerals, and `--build-dir ../measure/<name>`. The gate reads the original measurement directory.

## Pin, BASE tooling, numerals

`evidence_gate.py` comes from a pinned Refinery commit, not the tip of `main`: `GATE_COMMIT` and `GATE_SHA256` in the `fetch` step's `env`. The job fetches Refinery `main` in full, requires the commit to exist and be an ancestor of that `main`, archives the gate from `GATE_COMMIT`, and fails (exit 2) if its sha256 differs from the pin. To bump, set `GATE_COMMIT` to a Refinery `main` commit and `GATE_SHA256` to the sha256 of `docs/quality-framework/gates/evidence_gate.py` at that commit, through a reviewed figure-repo PR. `test_gate_pin_matches_a_real_refinery_commit` checks the pair against the Refinery checkout. In `build+check`, `scripts/` and `justfile` are replaced with the `BASE_SHA` copies before any build, so a script change takes effect one merge later (figure sources and `lib/` stay at HEAD). Each gated figure must also have a regular `figures/<name>/numerals.json` at `HEAD_SHA` (else `FAIL qf-figure: figures/<name>/numerals.json missing`); it is staged read-only as `../manifests/<name>.numerals.json` and passed to the gate as `--tracked-numerals`.

## Threat model & residuals

- **Process cleanup race (residual)**: A process forking faster than the kill rounds could still slip through. Per-phase cgroups with `cgroup.kill` are the full fix and require runner changes.
- **What the gate protects**: catches figure evidence mistakes and isolates the judge (the job workspace, `../judge`, and `../manifests` are root-owned and not writable by `builder`, so `builder` cannot rename or tamper with them), the build from the judges (separate users and homes, builder processes killed and the tree made read-only before any check), symlinks (rejected right after `fetch`, closing symlinked `figures/`, `vendor/`, `out/`, `manifests/`, and `SOURCE.md`), the Gitea token (`fetch` step only, stripped before `builder` runs via `env -i`), the local `socat` relay (closed at the end of `fetch` and verified unreachable before the build), and the Docker daemon (`docker_host: "-"`, `network: "none"`, `:ro` socket mount).
- **Parser risk** remains. A parser exploit in FreeCAD or Chrome running as qfgate could still forge that figure's outputs. It can't rewrite the root-owned gate or tooling.
- **A PR that edits `evidence.toml` supplies its own expected hashes**: by design, a changed figure needs a new manifest, and the reviewer sees the toml diff. A PASS means "the build reproduces the manifest in this PR", not "the figure didn't change".
- **Replay** remains possible because PR code can emit old geometry. Review the generator and data changes even when the manifest matches.
- **Crossings** come from the checks JSON produced by BASE tooling in phase B. The gate requires one entry per figure (ids 1..N, no duplicates) and zero crossings in each. It does not independently measure geometry.
- **check-figure runs figure code (residual)**: its rebuild check runs the PR's `build.mjs` under node as `checker` (with `scripts/` from `BASE_SHA`). That code could interfere with the rest of that `check-figure.py` run, the figure repo's policy layer. It can't reach `evidence_gate.py`: every `checker` process is killed first, and `qfgate` is a separate user.
- **Remove the push mirror first.** The mirror copies every pushed ref before CI runs, so CI can only detect exposure. Use the local pre-push hook (`hooks/git/invention-prepush.py`) and remove the mirror and its listing before pushing invention material. Deleting the listing in the same PR still fails because BASE lists the mirror.
- **Legacy figures aren't gated yet (residual)**: a figure dir that exists at `BASE_SHA` with no `SOURCE.md` at `BASE_SHA` is skipped (`skip <n>: legacy (no SOURCE.md at base)`). Both facts are read from BASE, so a PR that deletes a gated figure's `SOURCE.md` stays gated. A new figure without `SOURCE.md` fails the job. A figure that is gated at BASE (a regular `SOURCE.md`, not an invention) and is removed or moved in the PR also fails the job, so a gated figure can't be moved into a legacy dir to escape. Every lookup is a checked `git ls-tree`: a git error stops the job instead of reading as "absent", and only a tree counts as a figure dir and only a regular blob as `SOURCE.md` or `evidence.toml`. A legacy figure enters the gate once a merged PR gives it a `SOURCE.md` and an `evidence.toml`. Until then, changes to it are reviewed by hand. On 2026-12-11 that was bloom-a, bloom-b and token-bucket in anatomy-lab.
- **Every manifest read is checked first**: a selected figure with no `evidence.toml` at BASE or HEAD fails with `FAIL qf-figure: figures/<n>/evidence.toml missing`, and one the PR deletes fails with `... deleted in this PR`. No `git show` runs on a path that wasn't confirmed to exist. The first live run (anatomy-lab #7) died on a bare git error here instead.
- **pdftoppm on a phase B PDF (residual, low)**: `evidence_gate.py` renders the PDF as `qfgate`, not root, and can't open the `0600` Gitea socket. A poppler bug would land in an unprivileged, network-less user.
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
