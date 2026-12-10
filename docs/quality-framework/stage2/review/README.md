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
  --ledger /var/lib/qf-review/review-quota.jsonl --repo bill/qf-voice --pr 12 --head <sha> --out result.json
echo "exit $?"
```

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

## Undo

Nothing runs this script until the qf-voice workflow calls it. To retire it, remove the workflow's status
from qf-voice's required checks, delete the workflow, then delete `.quality/review/` there and this folder here.
