# Stage 2 review gate (gates b and c)

`review.py` asks a model to review a pull request and turns its answer into one status. It's the script
behind the runner-produced design review (gate b) and adversarial review (gate c) in PLAN.md Stage 2.
It is separate from the Stage 1 floor gates in `../../gates/` and shares no code with them.

The pilot repo (qf-voice) vendors a copy into its own `.quality/review/`. The workflow runs the copy from
the pull request's BASE commit, so a pull request can't change its own reviewer.

## What it does

1. Reads the diff (and, for gate b, the design document) as text. It never runs anything from the pull request.
2. Defuses chat-template control tokens and hidden Unicode in that text, then wraps it in data markers that
   carry a per-run random nonce.
3. Sends one request to the configured reviewer (`reviewer = "local"` or `"cloud"` in the config) at
   temperature 0 and asks for JSON findings.
4. Checks the JSON strictly and computes the verdict itself:
   - any `critical` or `high` finding → **FAIL**;
   - gate b only: any of the six design sections not answered → **FAIL**;
   - otherwise → **PASS**.

The model's own words ("PASS", "looks good") never decide the verdict.

## The three results

Each run prints one line, `PASS|FAIL|ERROR qf-review/<gate>: <reason>`, and exits 0, 1 or 2.

| Result | Exit | Means | What to do |
| --- | --- | --- | --- |
| PASS | 0 | The reviewer answered and found nothing critical or high. | Nothing. |
| FAIL | 1 | The reviewer answered and found a real problem. | Read the findings in the result JSON and fix the code. |
| ERROR | 2 | There is no verdict. The review didn't happen or couldn't be trusted. | Look at `error_kind` and re-run once the cause is gone. |

An ERROR is never a judgement on the code. It blocks the merge the same way a FAIL does, because a
missing review must never count as a pass.

### Telling an ERROR apart from a FAIL

Read the first word of the status line, or `status` and `error_kind` in the result JSON (`--out`):

| `error_kind` | Cause | Fix |
| --- | --- | --- |
| `reviewer_busy` | Heretic answered 429/503, timed out, or had no free slot within `max_wait`. It has 2 slots shared by every session. | Wait, then re-run the job. |
| `reviewer_unavailable` | Nothing answered: Heretic is stopped (game or freeplay mode), or its socket is missing. | Start Heretic, then re-run the job. There is no fallback to cloud. |
| `quota` | A cloud cap or the local per-head guard is used up. | Raise the applicable limit in the BASE config. For the cloud weekly cap, calls also expire after 7 days. |
| `malformed` | The model's JSON was invalid twice. | Re-run. If it repeats, check the model and the prompt. |
| `input` | The diff or doc is empty, blank, too large, not UTF-8, or has a backtick run over 64. | Split the pull request, or fix the file. |
| `config` | The config is invalid, or cloud was chosen without a credential file. | Fix the BASE config. |
| (none) | `internal error: <Class>` — a bug in the script. | Report it; the gate stays closed. |

## Run it by hand

```bash
python3 review.py --gate adversarial --config review.toml --diff pr.diff \
  --ledger ./scratch-ledger.jsonl --repo bill/qf-voice --pr 12 --head <sha> --out result.json
echo "exit $?"
```

The ledger here is a scratch file on purpose. The live ledger,
`/var/lib/ci-qfgate/qf-review/review-quota.jsonl`, belongs to `ci-qfgate`, so a hand run can't open it,
and it shouldn't count hand runs anyway.

For gate b add `--gate design --doc docs/design.md`.

## The quota ledger

The runner checks quota and writes every reviewer call to the ledger before it is made, including retries,
under the same lock. The runner owns the ledger. Jobs that run pull request code must never be able to write it.

- `[quota] cloud_per_pr` defaults to 3 cloud calls per repository and PR.
- `[quota] cloud_per_week` defaults to 40 cloud calls across repositories and PRs over a rolling 7 days.
- `[quota] local_per_head` defaults to 3 local calls per repository, PR, and head SHA.

Rename `per_pr` and `per_week` to `cloud_per_pr` and `cloud_per_week` in existing configs. The old
keys now produce a config error. A ledger line the script can't parse counts against both cloud caps
and the local head guard.

The result JSON reports `calls_this_head` across both reviewers and `cloud_calls_this_pr` for cloud
calls on the PR. These counters include the latest call written by the run and start at zero before
the run records a call.

## Bench

`bench.py` runs each case in a folder N times and checks every run gave the expected verdict:

```bash
python3 bench.py --config bench.toml --ledger bench-ledger.jsonl --cases cases/ --runs 3 --out report.json
```

Each case is a folder with `diff`, an optional `doc`, and `case.toml`:

```toml
gate = "adversarial"
expect = "fail"                  # or "pass"
must_mention = ["sanitize"]      # optional: a FAIL counts only if a critical/high finding names one of these
```

The report gives each run's verdict, findings, wait time and model run time. Use a separate ledger for
bench and raise `local_per_head` in the bench config to accommodate extra retries. Each run uses a
unique head, so 1–3 calls per head are normally enough.

## Tests

```bash
python3 -m pytest -q docs/quality-framework/stage2/review
```

The tests use fake reviewer servers on a unix socket and on localhost. They need no network and no model.
`deploy/test_deploy.py` lints the workflow template, the runner config and the bridge unit: no docker in the
workflow, no extra mounts, base-commit judge, no `${{ }}` in shell, and that the socket path agrees between
all three.

Both jobs check that `review.py` exists immediately after extracting the base archive. The review writes
`in/result.json`, and an always-run step logs every finding and expert note, plus the design section results.
If the file is absent, the step prints `no review result` and exits successfully.

## Deploy on the host

`deploy/` holds the three host pieces:

- `qf-review.yml`: the template for qf-voice's `.gitea/workflows/qf-review.yml`. It runs on the runner
  labelled `qf-review`. Each job fetches the PR, takes `.quality/review/` and `.quality/review.toml` from the
  BASE commit, and runs `review.py` directly in the job container with `python3 -I -B`.
  The design job passes at once when `docs/design.md` is unchanged, so both contexts can be required.
- `runner-config.yaml`: the config of the `qf-review-voice` runner. Jobs run on the rootless `ci-qfgate`
  daemon, the same as the gate B runners. Jobs get one host path, `/var/lib/ci-qfgate/qf-review`, mounted at
  `/run/qf-review`. It holds the Heretic socket and the quota ledger. Container root in a job maps to
  `ci-qfgate`, so the job can open the 0600 socket.

**The docker daemon socket never enters a job.** The daemon is shared with other repos' gate jobs, and a PR
runs its own HEAD workflow (see below). A job that could reach the daemon could tamper with those jobs.
`runner-config.yaml` mounts only the qf-review dir, and `test_deploy.py` fails if the workflow mentions docker
or adds containers, services or volumes.

`docker_host` must be `"-"`. A unix socket path there, or an empty value that resolves to one, makes the runner
mount the daemon socket into every job container. That happened here until 2026-12-11: a probe PR (qf-voice run 1981) found
`/var/run/docker.sock` inside a qf-review job. Every job run until then was our own bench or setup work. The
runner reaches the daemon through `DOCKER_HOST` in its own container instead (`review-runner.sh` sets it), and
`test_deploy.py` fails unless `docker_host` is `"-"`, the options are exactly the one qf-review mount, and
`container.network` is unset. Gate B differs on purpose: its base-commit judge starts an offline sandbox, so its jobs need the
socket.

**Keep the job image.** `ci-docker-prune-qfgate.timer` (daily, 04:40) removes images older than 7 days that no
container uses. On 2026-12-11 it removed `local/mx-runner:25`, and every review job failed at the image pull.
A stopped keeper container per pinned image (`qf-keep-<name>`, label `qf-keeper=1`) keeps it.
`review-runner.sh up` creates missing keepers, and `status` prints `keeper MISSING` if one is gone. By hand,
through the ci-qfgate daemon: `docker create --name qf-keep-mx-runner-25 --label qf-keeper=1 --network none
local/mx-runner:25 true`.

What this gives up: an earlier draft ran `review.py` in a second `--network none` container inside the job.
That needed the daemon socket in the job, so it's gone. The job has the same network as any gate job. That's
acceptable here because `review.py` comes from BASE and nothing from the PR is executed. Rootless docker also
blocks the host loopback by default, so Heretic on 127.0.0.1:8090 is reachable only through the socket.
- `qf-review-bridge.service`: a system unit that runs socat as `ci-qfgate`. It listens on
  `/var/lib/ci-qfgate/qf-review/heretic.sock` and forwards to Heretic on 127.0.0.1:8090, at most 2
  connections at once. The job's container root maps to `ci-qfgate`, so only those jobs can open the socket.
  The quota ledger sits in the same `ci-qfgate`-only folder. It isn't a `ci-qfgate` user unit, because
  lingering `ci-qfgate` would also start the user-level `docker.service` in its home, a second rootless
  daemon next to `ci-docker-qfgate.service`.

Install the bridge by hand (root):

```bash
sudo install -d -o ci-qfgate -g ci-qfgate -m 0700 /var/lib/ci-qfgate/qf-review
sudo install -o ci-qfgate -g ci-qfgate -m 0600 /dev/null /var/lib/ci-qfgate/qf-review/review-quota.jsonl
sudo install -m 0644 docs/quality-framework/stage2/review/deploy/qf-review-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now qf-review-bridge.service
```

Check it: `systemctl is-active qf-review-bridge` prints `active`, and
`sudo runuser -u agent -- test -w /var/lib/ci-qfgate/qf-review/heretic.sock` exits non-zero.

Take it out:

```bash
sudo systemctl disable --now qf-review-bridge.service
sudo rm /etc/systemd/system/qf-review-bridge.service
sudo systemctl daemon-reload
sudo cp /var/lib/ci-qfgate/qf-review/review-quota.jsonl ~/review-quota.backup.jsonl   # keep the counts
sudo rm -r /var/lib/ci-qfgate/qf-review
```

When Heretic is stopped (game or freeplay mode) the bridge stays up: socat accepts, the TCP connect fails,
and the job ends in `ERROR qf-review/<gate>: ... reviewer_unavailable`, never in FAIL. The bridge restarts
itself (`Restart=always`) and comes back after a reboot (`WantedBy=multi-user.target`).

### What this doesn't protect

Gitea runs the workflow file from the PR's HEAD, not from main. So a PR that edits
`.gitea/workflows/qf-review.yml` runs its own steps on the `qf-review` runner: a shell in a job container, as
`ci-qfgate`'s container root, with the qf-review dir mounted. Those steps can:

- post a green `QF review / …` status for that head commit;
- add lines to the quota ledger, or empty it;
- use the Heretic socket directly (still at most 2 connections, through socat);
- use the job's network, like any gate job.

They can't reach the docker daemon, other jobs or any other host path (`runner-config.yaml`).

Such a PR can never merge, because qf-voice's main protects `.gitea/workflows/**`. Merge safety rests on that
one pattern staying in qf-voice's `protected_file_patterns`. Take it out and a PR can make its own review
green and merge.

The ledger can be changed by a PR that will never merge, so the caps are best effort, not a control. Today
that costs Heretic load and resets local per-head counts. Before `reviewer = "cloud"` is turned on, move the
counting into a host-side proxy that jobs can't reach.

Prove the pattern is in place after setup, and again whenever qf-voice's branch protection changes. This
prints `ok` or exits non-zero:

```bash
curl -s -H "Authorization: token $TOKEN" \
  http://<gitea>/api/v1/repos/bill/qf-voice/branch_protections/main \
  | python3 -c 'import json,sys; p=json.load(sys.stdin)["protected_file_patterns"].split(";"); assert ".gitea/workflows/**" in p, p; print("ok")'
```

By hand in the browser: qf-voice → Settings → Branches → `main` → "Protected file patterns" must list
`.gitea/workflows/**`.

## Undo

Nothing runs this script until the qf-voice workflow calls it. To retire it, remove the workflow's status
from qf-voice's required checks, delete the workflow, then delete `.quality/review/` there and this folder here.
